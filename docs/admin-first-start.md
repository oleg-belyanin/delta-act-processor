# Первый запуск процессора актов в закрытом контуре

**Первое обращение к администратору — выполнить только этап 0 и остановиться.** Используйте эту инструкцию из ветки main. В файле из архива и тега v2026.12.29.2 этапа 0 ещё нет. Для обследования не нужны архив выпуска, Docker на VDI или ключ модели.

## 0. Windows VDI · обследование до установки

Откройте новое окно Git Bash из Git for Windows и вставьте блок целиком. Введите только SSH-логин оператора. Пустая строка пропускает SSH. Нужен заранее проверенный ключ хоста `ocr.delta.local` и вход по ключу или через агент. Если их ещё нет, пришлите частичную сводку. Не отключайте проверку ключа хоста.

На ВМ выполняются только проверки чтения. Блок не устанавливает пакеты, не запускает сервисы или OCR, не применяет настройки, не читает секреты и не создаёт файлов отчёта. Вход SSH и запросы могут отражаться в штатном аудите. Проблема одной проверки не останавливает остальные.

**Публикация.** После диагностики на экране появится сводка между `BEGIN_STAGE0` и `END_STAGE0`. Для отправки этой сводки в GitHub введите по скрытому запросу на VDI короткоживущий fine-grained token для `oleg-belyanin/delta-act-processor` с правом Issues на чтение и запись. Права записи кода не требуются. Нужен доступ VDI к `api.github.com:443`. Каждая успешная отправка создаёт одну публичную задачу GitHub Issues от имени владельца токена. Имя его учётной записи и время будут видны. Введите токен только если сводку можно публиковать. Введите его после приглашения GitHub Issues token. Enter без токена оставляет результат на экране. Не вставляйте секреты в команды.

```bash
(
  set +x +e +u +a
  trap - ERR
  export LC_ALL=C
  unset stage0_token
  printf 'SSH login (Enter to skip): '
  IFS= read -r login
  printf '\n'
  repo=oleg-belyanin/delta-act-processor
  tag=v2026.12.29.2
  asset="https://github.com/$repo/releases/download/$tag/act-processor-$tag.tar.gz"
  summary=''
  report() {
    case "$2" in OK|CHECK|UNKNOWN|MISSING|SKIP|TIMEOUT) ;; *) return ;; esac
    summary+="\n$1=$2"
  }
  for tool in git ssh scp curl sha256sum awk; do
    if command -v "$tool" >/dev/null; then report "vdi_$tool" OK
    else report "vdi_$tool" MISSING; fi
  done
  timer=()
  if [[ $(timeout --version </dev/null) == *coreutils* ]]; then
    timer=(timeout -k 3 120)
    refs=$(GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=false timeout -k 2 20 git -c credential.helper= \
      ls-remote --exit-code "https://github.com/$repo.git" "refs/tags/$tag")
    case $? in
      0) if [[ $refs == $'f7a4de58d29ab39cdb885daf6d1ec003ea2963a6\t'"refs/tags/$tag" ]]; then
           report release_tag OK
         else report release_tag CHECK; fi ;;
      124|137) report release_tag TIMEOUT ;;
      *) report release_tag UNKNOWN ;;
    esac
  else
    report release_tag SKIP
  fi
  probe_head() {
    local code
    code=$(curl -q -sIL --proto '=https' --proto-redir '=https' --max-redirs 5 \
      --connect-timeout 5 --max-time 15 -o /dev/null -w '%{http_code}' "$2")
    case $? in
      0) if [[ $code == 200 ]]; then report "$1" OK; else report "$1" CHECK; fi ;;
      28) report "$1" TIMEOUT ;;
      *) report "$1" UNKNOWN ;;
    esac
  }
  probe_head archive "$asset"
  probe_head checksum "$asset.sha256"
  probe_head github_api https://api.github.com/
  if nslookup -timeout=3 -retry=1 ocr.delta.local </dev/null | tr -d '\r' | grep -Eq '(^|[[:space:]])10\.77\.95\.68[[:space:]]*$'; then
    report vdi_dns OK
  else report vdi_dns UNKNOWN; fi

  remote=''
  ssh_state=SKIP
  if [[ $login =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]] && command -v ssh >/dev/null; then
    remote=$("${timer[@]}" ssh -T -F none -o BatchMode=yes -o StrictHostKeyChecking=yes \
      -o UpdateHostKeys=no -o ConnectTimeout=8 -o ConnectionAttempts=1 \
      -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o HostKeyAlias=ocr.delta.local \
      -l "$login" 10.77.95.68 'bash --noprofile --norc -s' <<'VM'
set +x +e +u
export LC_ALL=C
probe() {
  local name=$1
  shift
  "$@" >/dev/null 2>&1
  case $? in
    0) echo "$name=OK" ;;
    124|137) echo "$name=TIMEOUT" ;;
    126|127) echo "$name=MISSING" ;;
    *) echo "$name=CHECK" ;;
  esac
}
for t in bash tar sudo curl python3 docker timeout ss getent; do
  if command -v "$t" >/dev/null; then echo "$t=OK"; else echo "$t=MISSING"; fi
done
probe linux64 test "$(uname -sm)" = "Linux x86_64"
probe ubuntu grep -qx 'ID=ubuntu' /etc/os-release
probe os_version grep -Eq '^VERSION_ID="?24\.04"?$' /etc/os-release
probe cpu8 test "$(nproc)" -ge 8
probe ram32 awk '/^MemTotal:/ {ok=($2>=31*1024*1024)} END {exit !ok}' /proc/meminfo
probe python312 bash --noprofile --norc -c '[[ $(timeout 5 python3 -IBS --version) == "Python 3.12."* ]]'
probe ntp test "$(timeout 5 timedatectl show -p NTPSynchronized --value)" = yes
disk() {
  local row total free
  row=$(timeout 5 df -B1 --output=size,avail "$1") || return
  read -r total free <<<"${row##*$'\n'}"
  [[ $total =~ ^[0-9]+$ && $free =~ ^[0-9]+$ ]] && (( total >= $2 && free >= $3 ))
}
probe srv_space disk /srv 500000000000 5368709120
probe tmp_space disk /tmp 0 3221225472
probe home_space disk "$HOME" 0 2147483648
absent() { [[ -x ${1%/*} && ! -e $1 && ! -L $1 ]]; }
probe no_inbox absent "$HOME/act-inbox"
probe no_install absent /srv/act-first
probe no_production absent /srv/act-processor
for p in 80 443 5432 8000 8080; do
  sockets=$(timeout 5 ss -H -lnt "sport = :$p")
  if [[ $? == 0 ]]; then probe "free_$p" test -z "$sockets"
  else echo "free_$p=UNKNOWN"; fi
done
dns() {
  local answers
  answers=$(timeout 5 getent ahostsv4 "$1") || return
  awk -v ip="$2" '$1!=ip {bad=1} END {exit (!NR || bad)}' <<<"$answers"
}
probe ocr_dns dns ocr.delta.local 10.77.95.68
probe gateway_dns dns llmgate.delta.local 10.77.95.88
probe tls_files test -s /srv/act-pki/server.crt
probe key_present test -s /srv/act-pki/server.key
probe ca_present test -s /srv/act-pki/ca.pem
ca=()
if [[ -r /srv/act-pki/ca.pem ]]; then ca=(--cacert /srv/act-pki/ca.pem); fi
code=$(curl -q -s --noproxy '*' --connect-timeout 4 --max-time 8 "${ca[@]}" \
  -o /dev/null -w '%{http_code}' https://llmgate.delta.local:8443/v1/models)
case $? in
  0) probe gateway_401 test "$code" = 401 ;;
  28) echo gateway_401=TIMEOUT ;;
  *) echo gateway_401=UNKNOWN ;;
esac
unset DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
# Исключаем пользовательские настройки Docker. Проверяется системный плагин Compose.
export DOCKER_CONFIG=/proc
dock() { timeout 6 docker --host unix:///var/run/docker.sock "$@"; }
compose_version=$(dock compose version --short)
if [[ $compose_version =~ ^v?([0-9]+)\.([0-9]+) ]]; then
  major=${BASH_REMATCH[1]} minor=${BASH_REMATCH[2]}
  if (( major > 2 || (major == 2 && minor >= 20) )); then echo compose=OK
  else echo compose=CHECK; fi
else echo compose=UNKNOWN; fi
probe load_platform bash --noprofile --norc -c 'timeout 5 docker load --help | grep -q -- --platform'
if timeout 5 systemctl is-active --quiet docker.service; then
  echo engine_active=OK
  if version=$(dock version --format '{{.Server.Version}}'); then
    echo engine_access=OK
    if [[ $version =~ ^([0-9]+)\. ]]; then probe engine25 test "${BASH_REMATCH[1]}" -ge 25
    else echo engine25=UNKNOWN; fi
  else echo engine_access=CHECK; fi
  root=$(dock info --format '{{.DockerRootDir}}')
  if [[ $? == 0 && $root == /* ]]; then probe docker_space disk "$root" 0 5368709120
  else echo docker_space=UNKNOWN; fi
  unused() { local ids; ids=$(dock "$@") && [[ -z $ids ]]; }
  filter=label=com.docker.compose.project=act-first
  probe no_containers unused ps -aq --filter "$filter"
  probe no_volumes unused volume ls -q --filter "$filter"
  probe no_images unused image ls -q --filter 'reference=act-processor-*:v2026.12.29.2'
else
  echo engine_active=CHECK
fi
echo STAGE0_DONE
VM
)
    case $? in
      0) if [[ $remote == *STAGE0_DONE ]]; then ssh_state=OK; else ssh_state=CHECK; fi ;;
      124|137) ssh_state=TIMEOUT ;;
      *) ssh_state=CHECK ;;
    esac
  fi
  report ssh_session "$ssh_state"
  for field in bash tar sudo curl python3 docker timeout ss getent linux64 ubuntu os_version \
    cpu8 ram32 python312 ntp srv_space tmp_space home_space no_inbox no_install no_production \
    free_80 free_443 free_5432 free_8000 free_8080 ocr_dns gateway_dns tls_files key_present \
    ca_present gateway_401 compose load_platform engine_active engine_access engine25 docker_space \
    no_containers no_volumes no_images; do
    status=SKIP
    while IFS= read -r line; do
      case "$line" in
        "$field=OK") status=OK ;;
        "$field=CHECK") status=CHECK ;;
        "$field=UNKNOWN") status=UNKNOWN ;;
        "$field=MISSING") status=MISSING ;;
        "$field=TIMEOUT") status=TIMEOUT ;;
      esac
    done <<<"$remote"
    report "vm_$field" "$status"
  done
  printf 'BEGIN_STAGE0%b\nEND_STAGE0\n' "$summary"
  printf 'GitHub Issues token (hidden, Enter to skip): '
  IFS= read -rs stage0_token || stage0_token=''
  printf '\n'
  if [[ -z $stage0_token ]]; then
    echo GH_SKIPPED
  elif [[ $stage0_token =~ ^github_pat_[A-Za-z0-9_]+$ ]]; then
    body='{"title":"[OCR stage 0] v2026.12.29.2","body":"```text'"$summary"'\n```"}'
    result=$(printf 'Authorization: Bearer %s\n' "$stage0_token" | curl -q -s \
      --proto '=https' --connect-timeout 5 --max-time 25 -H @- \
      -H 'Content-Type: application/json' --data-binary "$body" -w '\n%{http_code}' \
      "https://api.github.com/repos/$repo/issues")
    rc=$?
    unset stage0_token
    http=${result##*$'\n'}
    if [[ $rc == 0 && $http == 201 ]]; then
      if [[ $result =~ \"number\"[[:space:]]*:[[:space:]]*([0-9]+) ]]; then
        printf 'GH_CREATED https://github.com/%s/issues/%s\n' "$repo" "${BASH_REMATCH[1]}"
      else echo GH_CREATED; fi
    elif [[ $http =~ ^[1-5][0-9][0-9]$ ]]; then echo "GH_HTTP=$http"
    else echo GH_UNCONFIRMED; fi
  else echo GH_TOKEN_FORMAT; fi
  unset stage0_token
  :
) 2>/dev/null || :
```

**На этом остановитесь.** При `GH_CREATED` результат уже находится в Issues репозитория. Снимок экрана и письмо не нужны. При `GH_UNCONFIRMED` проверьте список Issues перед повтором, чтобы не создать дубликат. При `GH_HTTP=401/403/404` проверьте доступ токена к репозиторию и Issues. При `GH_SKIPPED`, `GH_TOKEN_FORMAT` или сбое отправки передайте только текст между маркерами по внутреннему каналу. Не копируйте приглашения оболочки, логи или ключи. Для нового прогона запустите весь блок повторно.

`OK` означает, что выполнен указанный тест. `CHECK` требует разбирательства, `UNKNOWN` — результат не установлен, `MISSING` — нет команды, `TIMEOUT` — истекло время, `SKIP` — нет доступа или не выполнена зависимость. Отчёт не содержит сырых ответов, логинов, адресов, имён контейнеров, путей или версий ПО на стенде.

- `release_tag` проверяет SHA-1, `archive` и `checksum` проверяют доступ по HEAD без скачивания. При блокировке HEAD потребуется проверка браузером. SSH идёт по закреплённому IP независимо от готовности DNS. `ssh_session=CHECK` возможен при неизвестном ключе хоста, отказе входа или обрыве связи.
- `cpu8` и `ram32` сверяют 8 логических CPU и минимум 31 ГиБ видимой памяти с учётом резерва ОС. `srv_space` проверяет 500 ГБ ёмкости. Ориентиры свободного места для первичного обследования — 5 ГиБ для /srv и Docker, 3 ГиБ для /tmp, 2 ГиБ для домашнего каталога. Это предварительные оценки. На общем разделе учитывайте суммарный расход.
- `free_*` означает свободный TCP-порт. `no_*` означает отсутствие соответствующего каталога, контейнеров, томов или образов выпуска. При обнаружении установки ничего не удаляйте. Проверки Docker обращаются к локальному демону только при активной службе. `sudo` показывает наличие утилиты. Пороговые проверки — Ubuntu 24.04, Python 3.12, Docker Engine ≥25 и Compose ≥2.20. Другую согласованную ОС, права оператора и доступ к закрытым каталогам подтверждают отдельно перед установкой.
- Проверки PKI определяют видимость непустых файлов без чтения ключа. `gateway_401` ожидает HTTP 401 без авторизации при доверенном TLS. Проверка модели и её прав выполняется на шаге 5. Отсутствие доступа к модели не блокирует просмотр документации.

## После разбора этапа 0

После подтверждения готовности выполните шаги 1–4 и пришлите отчёт о документации. Ключ LiteLLM можно получить позже. Затем проверьте обработку на базовой Qwen3.8 по шагам 5–6 и пришлите отчёт о процессоре. Используйте только синтетические данные из команд. Рабочие акты на этот стенд не отправляйте.

На Windows VDI нужны браузер и Git Bash из Git for Windows. Docker, Python и права на запуск контейнеров нужны на Linux ВМ. Копируйте каждый блок целиком. В шагах 1–6 при ошибке остановитесь и перейдите к разделу «Что прислать». Не включайте трассировку команд и не отключайте проверку TLS и SSH.

## 1. Windows VDI · Git Bash · проверка доступа

Получите у владельца выпуска по доверенному каналу тег вида `vYYYY.MM.DD.N`, полный SHA-1 коммита (40 строчных hex) и SHA-256 архива (64 строчных hex). У инфраструктуры получите SSH-логин и отпечаток ключа хоста. При первом подключении сверьте отпечаток до подтверждения. Для доступа к GitHub используйте штатный вход в браузере или Git Credential Manager. Токены в URL и команды не вставляйте.

```bash
set +x
repo=https://github.com/oleg-belyanin/delta-act-processor.git
(
  set -euo pipefail
  read -rp 'SSH login: ' login
  host="$login@ocr.delta.local"
  for x in git ssh scp curl sha256sum awk; do command -v "$x" >/dev/null; done
  git --version
  git ls-remote --exit-code "$repo" HEAD
  ssh "$host" 'set -e
    uname -sm
    nproc
    free -h
    df -h /srv /tmp "$HOME"
    python3 --version
    docker version --format "{{.Server.Version}}"
    docker compose version
    docker load --help | grep -- --platform
    timedatectl show -p NTPSynchronized
    getent ahostsv4 ocr.delta.local | cut -d" " -f1 | sort -u
    ss -lnt "( sport = :80 or sport = :443 )"
    test ! -e /srv/act-first
    test ! -e "$HOME/act-inbox"
    echo PREFLIGHT_OK'
)
```

Ожидаются 40 hex и HEAD (информация о доступе), Linux x86_64, 8 vCPU, 32 ГБ RAM, SSD 500 ГБ с местом под распаковку и Docker, Python 3.12, Docker с `load --platform`, Compose ≥2.20 с `up --wait`, NTP=yes, адрес `10.77.95.68`, только заголовок списка портов и `PREFLIGHT_OK`. Проверьте свободное место также на разделе данных Docker. Нужны Bash, sudo, tar, curl, iproute2 и coreutils на ВМ. При существующей установке или занятых портах не продолжайте.

Сеть должна разрешать VDI → GitHub и загрузку вложений Releases в окно передачи, VDI → ВМ по SSH 22 и HTTPS 443. На ВМ разрешены только согласованные клиенты, 80 для перенаправления, 443 для HTTPS. Запрещены внешний интернет у runtime, публикация БД и внутренних портов приложения. Для первичной передачи GitLab, Harbor и Artifact Keeper не нужны.

## 2. Windows VDI · Git Bash · перенос

В браузере откройте `https://github.com/oleg-belyanin/delta-act-processor`, выберите **Releases → согласованный тег → Assets**. В папку Downloads скачайте два вложения `act-processor-<тег>.tar.gz` и `act-processor-<тег>.tar.gz.sha256`. Автоматические Source code ZIP и tar.gz не содержат Docker-образов. Если вложений нет, сообщите владельцу и остановитесь.

В том же Git Bash выполните блок. Если папка загрузок перенаправлена, замените `$HOME/Downloads` на её путь в формате Git Bash, например `/c/Transfer`.

```bash
(
  set -euo pipefail
  cd "$HOME/Downloads"
  read -rp 'SSH login: ' login
  host="$login@ocr.delta.local"
  read -rp 'VERSION: ' v
  read -rp 'Commit SHA-1: ' rev
  read -rp 'Bundle SHA-256: ' sum
  [[ $v =~ ^v[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]+$ ]]
  [[ $rev =~ ^[0-9a-f]{40}$ && $sum =~ ^[0-9a-f]{64}$ ]]
  refs=$(git ls-remote --exit-code "$repo" "refs/tags/$v" "refs/tags/$v^{}")
  commit=$(awk -v t="refs/tags/$v" '$2==t {a=$1} $2==t"^{}" {b=$1} END{print b?b:a}' <<<"$refs")
  test "$commit" = "$rev"
  b="act-processor-$v.tar.gz"
  test "$(awk 'NR==1 {print $1}' "$b.sha256")" = "$sum"
  printf '%s  %s\n' "$sum" "$b" | sha256sum -c -
  ssh "$host" 'umask 077; mkdir act-inbox'
  scp "./$b" "./$b.sha256" "$host:act-inbox/"
  printf '%s\n' "$v" "$rev" "$sum" | ssh "$host" 'umask 077; cat >act-inbox/expected'
  echo "TRANSFER_OK $v $rev $sum"
)
```

Дождитесь `OK` и `TRANSFER_OK`. Проверяется коммит тега, для аннотированного тега используется строка с `^{}`. Если `act-inbox` уже существует, не перезаписывайте его. При обрыве согласуйте новый пустой каталог.

## 3. Linux ВМ · проверка выпуска и запуск без модели

Откройте **второе окно** Git Bash, подключитесь командой `ssh ЛОГИН@ocr.delta.local`, заменив ЛОГИН. Все блоки Linux выполняйте в Bash этой SSH-сессии. Вводите пароль sudo только при штатном запросе. До запуска PKI должна разместить на ВМ в защищённом каталоге `/srv/act-pki` файлы `server.crt` (полная цепочка, SAN ocr.delta.local и 10.77.95.68) и соответствующий `server.key` для nginx. Установите доверие к УЦ на ВМ и VDI через администратора PKI. Не передавайте ключ через GitHub или VDI.

```bash
(
  set -euo pipefail
  cd "$HOME/act-inbox"
  mapfile -t ids < expected
  v=${ids[0]} rev=${ids[1]} sum=${ids[2]}
  [[ $v =~ ^v[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]+$ ]]
  [[ $rev =~ ^[0-9a-f]{40}$ && $sum =~ ^[0-9a-f]{64}$ ]]
  d="act-processor-$v"
  b="$PWD/$d.tar.gz"
  test "$(awk 'NR==1 {print $1}' "$b.sha256")" = "$sum"
  printf '%s  %s\n' "$sum" "$b" | sha256sum -c -
  test ! -e "$d"
  tar -xzf "$b"
  python3 - "$d/manifest.json" "$v" "$rev" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
s = m["source"]
if (m["version"], s["commit_sha"], s["worktree_dirty"], m["platform"]) != (sys.argv[2], sys.argv[3], False, "linux/amd64"):
    sys.exit("MANIFEST_MISMATCH")
print("MANIFEST_OK", m["version"], s["commit_sha"])
PY
  sudo mkdir -m 700 /srv/act-first
  sudo chown "$(id -u):$(id -g)" /srv/act-first
  umask 022
  tar -xzf "$d/source/$d-source.tar.gz" -C /srv/act-first
  cd /srv/act-first
  python3 scripts/verify_release.py "$b" --load-only
  echo VERIFIED > .verified
)
```

Продолжайте только после `MANIFEST_OK`, четырёх строк `OK act-processor-...` с Image ID и digest, `OFFLINE RELEASE VERIFIED`. Дальше используется отдельный проект `act-first`. Убедитесь, что проекта и его томов ещё нет. Команды рассчитаны на выделенную ВМ с обычным Docker без переназначения UID. Значения секретов генерируются на ВМ, не выводятся. Передайте их на хранение по принятой процедуре управления секретами.

```bash
set +x
cd /srv/act-first
compose_first() {
  env -i HOME="$HOME" PATH="$PATH" docker compose -p act-first --env-file .env \
    -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml "$@"
}
(
  set -euo pipefail
  test "$PWD" = /srv/act-first
  test -f .verified
  existing=$(docker ps -aq --filter label=com.docker.compose.project=act-first)
  volumes=$(docker volume ls -q --filter label=com.docker.compose.project=act-first)
  test -z "$existing$volumes"
  umask 077
  v=$(cat VERSION)
  gid=$(docker run --rm --pull never --network none --entrypoint id "act-processor-nginx:$v" -g)
  sudo install -d -m 0750 -g "$gid" docker/nginx/certs
  for file in server.crt server.key; do
    sudo test -s "/srv/act-pki/$file"
    sudo install -m 0640 -g "$gid" "/srv/act-pki/$file" "docker/nginx/certs/$file"
  done
  sudo bash scripts/prepare_dirs.sh
  set -C
  {
    python3 scripts/generate_secrets.py
    printf 'VERSION=%s\n' "$v"
    echo 'CORS_ORIGINS=https://ocr.delta.local'
    echo 'LLM_GATEWAY_BASE_URL=https://llmgate.delta.local:8443'
    echo 'LLM_GATEWAY_MODEL=qwen3.8'
  } > .env
  compose_first config --quiet
  compose_first up -d --no-build --pull never --wait --wait-timeout 240
  compose_first ps --format 'table {{.Service}}\t{{.Health}}\t{{.Ports}}'
)
```

Ожидаются `healthy` у db, api, frontend, nginx. Публикация портов хоста разрешена только у nginx. До шага 5 ключ шлюза отсутствует. Просмотр документации работает, вызовы распознавания пока не выполняйте. При новом SSH-входе повторите только `cd` и определение `compose_first` из начала блока.

## 4. Проверка документации и первый отчёт

**Linux ВМ**. Проверьте, что через nginx приходит схема v2, что БД подключена и что рабочий метод требует ключ.

```bash
python3 - <<'PY'
import json, urllib.request, urllib.error
def fetch(path):
    with urllib.request.urlopen("https://ocr.delta.local" + path, timeout=15) as r:
        if r.status != 200 or r.headers.get_content_type() != "application/json":
            raise SystemExit("HTTP_OR_TYPE_ERROR")
        return json.load(r)
if fetch("/health") != {"status":"OK", "db":"connected"}:
    raise SystemExit("DB_ERROR")
s = fetch("/v2/openapi.json")
paths = {"/v2/process-act":"post", "/v2/process-act/{request_id}":"get",
         "/v2/docs":"get", "/v2/openapi.json":"get"}
if (s["openapi"] != "3.1.0" or s["info"]["version"] != "2.0.0" or
    set(s["paths"]) != set(paths) or any(m not in s["paths"][p] for p,m in paths.items()) or
    set(s["webhooks"]) != {"job.completed","job.failed","verification.completed"}):
    raise SystemExit("SCHEMA_ERROR")
try:
    fetch("/v2/process-act/TEST-AUTH")
except urllib.error.HTTPError as e:
    if e.code != 401:
        raise
else:
    raise SystemExit("AUTH_ERROR")
print("DOCS_OK db=connected openapi=3.1.0 api=2.0.0 paths=4 webhooks=3 no_key=401")
PY
```

**Windows VDI, первое окно Git Bash**. Корпоративный УЦ должен быть доверенным для curl и браузера.

```bash
(
  set -euo pipefail
  for p in /health /v2/docs /v2/docs/rapidoc-15.0.0.min.js /v2/openapi.json; do
    curl -fsS --max-time 30 -o /dev/null -w "$p %{http_code} %{content_type} %{size_download}\n" "https://ocr.delta.local$p"
  done
)
```

Ожидаются четыре HTTP 200 и ненулевые размеры. По порядку типы должны быть JSON, HTML, JavaScript, JSON. Откройте `https://ocr.delta.local/v2/docs` на VDI. Проверьте отображение схем и описаний POST и GET, загрузку JS с того же узла без CDN. Не вводите ключи в RapiDoc и не нажимайте TRY. Сообщите первый результат, даже если доступ к модели ещё не выдан.

## 5. Linux ВМ · подключение LiteLLM

Попросите владельца платформы включить для отдельного виртуального ключа OCR **только `qwen3.8`** без thinking и без внешнего fallback. Нужна активная нода Qwen3.8-27B FP8 с поддержкой изображений. Получите ключ через защищённый канал. Не используйте мастер-ключ LiteLLM, ключ vLLM или входящий ключ Стройбата. `qwen3.8-ocr` зарезервирован для конечного варианта после обучения и приёмки LoRA.

Сетевая команда подтверждает разрешение OCR → `llmgate.delta.local` (10.77.95.88) по HTTPS 8443 и запрет прямого соединения OCR → `llm.delta.local:8000`. Попросите номер подтверждения правила запрета. Не открывайте прямой маршрут к GPU. PKI размещает на ВМ `/srv/act-pki/ca.pem` с доверенными УЦ шлюза и OCR без закрытых ключей. Из контейнера api должны разрешаться оба имени и быть доступны HTTPS шлюза и собственный вход nginx на 443 для проверки.

Выполните один раз в той же SSH-сессии. Если нужно вставить блок из буфера обмена, дождитесь запроса ключа перед его вводом. Будет короткое прерывание документации при пересоздании api и nginx. Ключ вводите только по скрытому запросу. Не вставляйте его в текст команды.

```bash
(
  set -euo pipefail
  cd /srv/act-first
  getent ahostsv4 llmgate.delta.local | cut -d' ' -f1 | sort -u
  sudo install -m 0444 /srv/act-pki/ca.pem config/gateway-ca.pem
  code=$(curl -sS --max-time 15 --cacert config/gateway-ca.pem -o /dev/null -w '%{http_code}' https://llmgate.delta.local:8443/v1/models)
  echo "MODELS_NO_KEY $code"
  test "$code" = 401
  test -t 0
  umask 077
  python3 - <<'PY'
import getpass, os, re, warnings
from pathlib import Path
warnings.simplefilter("error", getpass.GetPassWarning)
with Path(".env").open("r+") as f:
    if any(line.startswith("LLM_GATEWAY_API_KEY=") for line in f):
        raise SystemExit("ALREADY_CONFIGURED")
    key = getpass.getpass("LiteLLM OCR key: ")
    if not re.fullmatch(r"[A-Za-z0-9._~-]+", key):
        raise SystemExit("KEY_FORMAT_CHECK_WITH_OWNER")
    f.seek(0, os.SEEK_END)
    f.write("LLM_GATEWAY_CA_CERT=/app/config/gateway-ca.pem\nLLM_GATEWAY_API_KEY=" + key + "\n")
PY
  compose_first config --quiet
  compose_first up -d --no-build --pull never --wait --wait-timeout 240
  compose_first restart nginx
  compose_first up -d --no-build --pull never --wait --wait-timeout 240
  compose_first exec -T api python - <<'PY'
import httpx, os, ssl
e = os.environ
if e["LLM_GATEWAY_BASE_URL"] != "https://llmgate.delta.local:8443" or e["LLM_GATEWAY_MODEL"] != "qwen3.8":
    raise SystemExit("ROUTE_ERROR")
with httpx.Client(verify=ssl.create_default_context(cafile=e["LLM_GATEWAY_CA_CERT"]), timeout=15, trust_env=False) as c:
    r = c.get(e["LLM_GATEWAY_BASE_URL"] + "/v1/models",
              headers={"Authorization":"Bearer " + e["LLM_GATEWAY_API_KEY"]})
    print("MODELS_HTTP", r.status_code)
    if r.status_code != 200 or {x["id"] for x in r.json()["data"]} != {"qwen3.8"}:
        raise SystemExit("CHECK_OCR_KEY_OR_ROUTE")
    print("MODEL_OK qwen3.8 TLS_OK")
PY
)
```

Первый запрос без ключа должен вернуть `MODELS_NO_KEY 401`. Если шлюз возвращает другой код отказа, уточните его у владельца до продолжения. Контрольная точка с ключом — `MODELS_HTTP 200` и `MODEL_OK qwen3.8 TLS_OK`. Повторите шаг 4. Если ключ уже записан, не добавляйте его второй раз.

## 6. Linux ВМ · проверка API с двумя синтетическими страницами

Запускайте после шага 5. Команда из контейнера api обращается к HTTPS nginx по имени сервиса, использует входящий ключ только внутри процесса и создаёт одно новое тестовое задание. Ключ модели использует сам процессор. Ко времени прогона попросите владельца LiteLLM подтвердить по учёту успешные запросы `POST /v1/chat/completions` от клиента OCR на внутреннюю `qwen3.8`, версию vLLM, ревизию модели и отсутствие внешнего маршрута. Тела запросов и ответов не нужны.

```bash
compose_first exec -T api python - <<'PY'
import io, json, os, ssl, time, uuid
from datetime import datetime, timezone
import httpx
from PIL import Image, ImageDraw, ImageFont

def check(ok, reason):
    if not ok:
        raise SystemExit(reason)

rid = "TEST-" + uuid.uuid4().hex
print("START", datetime.now(timezone.utc).isoformat(), rid, flush=True)
started = time.monotonic()
pages, files = [], []
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
for n, (side, heading) in enumerate([("front","ЗАКАЗ-НАРЯД"), ("back","АКТ ПРИЁМКИ")], 1):
    img = Image.new("RGB", (1100, 1500), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate([heading + " № СЗ83-1", "Форма 15   07.12.2026", "ТЕСТ", "Итого 0 руб."]):
        draw.text((60, 60+i*90), line, font=font, fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    pages.append(dict(number=n, side=side, file_key=f"file-{n}", source_photo_id=f"{rid}-{n}",
                      document_type="act", document_subtype="form15", required=True))
    files.append(("files", (f"{side}.jpg", buf.getvalue(), "image/jpeg")))
ref = dict(schema="stroybat_reference_v1", act_number="СЗ83-1", date="07.12.2026",
           client=None, object_number=None, contract_number=None, address=None,
           executor_org=None, grand_total=0, items=[])
data = dict(request_id=rid, engineer_id="TEST", task_type="2", act_type="service_order",
            act_number=ref["act_number"], pages=json.dumps(pages), stroybat_data=json.dumps(ref))
url = "/v2/process-act"
auth = {"Authorization":"Bearer " + os.environ["API_KEY"]}
tls = ssl.create_default_context(cafile=os.environ["LLM_GATEWAY_CA_CERT"])
with httpx.Client(base_url="https://ocr.delta.local", verify=tls, timeout=30, trust_env=False) as c:
    check(c.post(url).status_code == 401, "AUTH_ERROR")
    check(c.post(url, headers=auth).status_code == 400, "VALIDATION_ERROR")
    print("AUTH_OK 401 VALIDATION_OK 400")
    r = c.post(url + "?wait=false", headers=auth, data=data, files=files)
    print("POST_HTTP", r.status_code, flush=True)
    check(r.status_code == 202 and r.json()["request_id"] == rid, "POST_ERROR")
    for _ in range(120):
        r = c.get(url + "/" + rid, headers=auth)
        check(r.status_code == 200, f"GET_HTTP {r.status_code}")
        j = r.json()
        check(j["request_id"] == rid, "WRONG_JOB")
        state = j["job_status"]
        if state == "COMPLETED":
            check(len(j["pages"]) == 2 and all(p["status"] == "PROCESSED" for p in j["pages"]), "PAGE_ERROR")
            check(j["verification_status"] in ("ACCEPTED","REJECTED","PENDING_REVIEW"), "RESULT_ERROR")
            print("GET_HTTP 200 COMPLETED PROCESSED=2", j["verification_status"],
                  "seconds", round(time.monotonic()-started))
            break
        check(state in ("QUEUED","PROCESSING"), "JOB_FAILED")
        time.sleep(5)
    else:
        raise SystemExit("POLL_TIMEOUT")
PY
```

Успех обработки — `POST_HTTP 202`, затем `GET_HTTP 200 COMPLETED PROCESSED=2` и подтверждение от шлюза. На тестовых страницах допустимы REJECTED и PENDING_REVIEW. Это проверка маршрута и завершения обработки, точность OCR по ней не оценивается. При таймауте не создавайте дубликат, передайте тестовый идентификатор.

## Что прислать после шагов 1–6

Сводка этапа 0 отправляется отдельно из первого блока. Передайте результаты по согласованному внутреннему каналу. Скопируйте **только** перечисленные строки и заполните пропуски. Если шаг не состоялся, укажите причину вместо OK.

```text
1. Документация — дата, время с часовым поясом, оператор
Git / Linux / Python / Docker / Compose, CPU, RAM, свободное место, DNS, NTP, порты
PREFLIGHT_OK / TRANSFER_OK с тегом, SHA-1, SHA-256 / MANIFEST_OK
4 строки OK act-processor-… с Image ID и digest / OFFLINE RELEASE VERIFIED
Сервис, Health, Ports для четырёх контейнеров
DOCS_OK и 4 строки curl с VDI
RapiDoc в браузере, POST и GET видны, CDN не требуется — да/нет

2. Процессор — дата, время с часовым поясом, оператор, тот же тег и SHA-1
Номер подтверждения запрета прямого GPU, версия vLLM, ревизия Qwen3.8
MODELS_NO_KEY / MODELS_HTTP / MODEL_OK / повтор шага 4
START с тестовым ID / AUTH_OK / POST_HTTP / GET_HTTP со статусами и длительностью
LiteLLM — число успешных вызовов OCR на qwen3.8 за интервал, внутренний маршрут подтверждён да/нет

Сбой — номер шага, VDI или ВМ, время, код выхода, HTTP-код или краткий тип ошибки
```

При ошибке сразу выполните `echo "$?"` в той же оболочке. Для диагностики контейнеров используйте на ВМ `compose_first ps --format 'table {{.Service}}\t{{.Health}}\t{{.Ports}}'`. При несовпадении хешей, ошибке TLS, 401/403 с ключом, 429 или 5xx передайте номер шага соответствующему владельцу выпуска, PKI или шлюза. Не отправляйте скриншоты, полные журналы, `docker inspect`, раскрытый Compose, переменные окружения, ключи, пароли, PEM, фото, запросы или ответы API. Не размещайте подробные отчёты шагов 1–6 на GitHub.

Для согласованной остановки этого стенда выполните на ВМ `compose_first stop`. Для возврата той же конфигурации после освобождения портов выполните `compose_first up -d --no-build --pull never --wait --wait-timeout 240` и повторите шаг 4. Не удаляйте тома и не запускайте повторно первичную установку поверх существующих данных.
