# Первый запуск процессора актов в закрытом контуре

**Сначала проверьте доступ по SSH. Выполните этап 0 и при необходимости проверки 0.1–0.8. До разбора результатов остановитесь.** Используйте эту инструкцию из ветки `main`. Выпуск для установки — `v2026.12.29.2`. Инструкция внутри архива старее. Для обследования не нужны архив выпуска, Docker на VDI или ключ модели. Этап 0 соответствует карточке 4.015 и завершается проверкой 0.8. Установку корня LiteLLM выполняйте только на шаге 5.А после проверки документации.

**Если обследование 0–0.8 завершено и разобрано, выполните только шаг 1 (4.018).** В новом окне Git Bash с выделенным ключом сначала повторите блок Б. После `PREFLIGHT_OK` остановитесь до допуска к переносу.

**Первый запуск включает HTTP и HTTPS одновременно.** Документация и API по HTTP доступны через nginx на `10.77.95.68:18080` без ожидания сертификата предприятия. Порт 80 сохраняет перенаправление на 443. HTTP передаёт ключи и данные открыто. До старта ограничьте 18080 доверенными источниками в сетевой политике с учётом публикации портов Docker. Используйте только синтетические данные и тестовый ключ. Для LiteLLM всегда нужен HTTPS. Версия архива остаётся прежней, блок шага 3 создаёт дополнение к конфигурации на ВМ. При неподдерживаемой версии Docker или неподтверждённом канале доставки остановитесь на шаге 1. В отчёте Trivy этого выпуска для PostgreSQL остаются две находки CRITICAL. Допускается только изолированный синтетический пилот. Не публикуйте порт БД.

## Подготовка SSH · Git Bash на Windows VDI

Если вход по ключу на `ocr.delta.local` уже работает без запроса пароля, переходите к этапу 0. Для новой VDI выполните А и Б. В новом окне с уже установленным ключом достаточно Б. Используйте личный профиль Windows и OpenSSH из Git for Windows. Не смешивайте его с агентом из PowerShell. Логин нужен от Linux ВМ, он может отличаться от логина VDI.

### А. Один раз · создание и регистрация ключа

Начните **сразу с блока А в Git Bash на Windows VDI**. До него входить на Linux не требуется. Цель подключения — `ocr.delta.local`, IP `10.77.95.68`, порт `22`.

**Блок А меняет настройки доступа.** Он создаёт пару ключей Ed25519 на VDI, сохраняет принятый ключ сервера в `known_hosts` и добавляет открытый ключ пользователя в `~/.ssh/authorized_keys` его учётной записи на ВМ. Нужны право на это изменение и действующий вход по паролю или клавиатурной аутентификации. Это отдельная операция до обследования.

1. Вставьте блок целиком. На запрос `Linux user` введите имя пользователя ВМ. Задайте непустую защитную фразу ключа VDI, повторите её при создании и ещё раз для сверки пары. Отпечаток `VDI user key` относится к вашему ключу.
2. После `Saved host fingerprints (VDI)` блок покажет уже известные на VDI отпечатки **сервера** по имени и IP. Если SSH узнал сервер, запрос подтверждения не появится. Если запрос появился и есть сохранённый отпечаток, сверьте весь `SHA256:…` для того же алгоритма. Подтверждайте только при совпадении.
3. **Только при первом входе без известного отпечатка** допускается ручное доверие при первом подключении (TOFU). Проверьте имя и адрес назначения. В запросе `Are you sure you want to continue connecting` введите `yes`, если принимаете первый ключ. Риск TOFU — подмену сервера при первом соединении нельзя исключить, и пароль может попасть на чужой узел. При сомнении введите `no` и остановитесь.
4. **При смене ключа остановитесь.** При `REMOTE HOST IDENTIFICATION HAS CHANGED`, несовпадении отпечатка, неожиданном адресе или повторном запросе доверия после успешного входа не вводите пароль. Не удаляйте записи из `known_hosts` и не отключайте проверку. При ошибке сохранения ключа не переходите к блоку Б.
5. Введите пароль Linux только в штатном запросе SSH. Пароль и защитная фраза не отображаются. Не вставляйте их в команды или GitHub.

```bash
set +x
(
  set -euo pipefail
  umask 077
  for tool in ssh ssh-keygen ssh-agent ssh-add awk; do command -v "$tool" >/dev/null; done
  IFS= read -rp 'Linux user: ' user
  [[ $user =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]] || { echo SSH_USER_INVALID; exit 1; }
  key="$HOME/.ssh/act-ocr-vdi"
  mkdir -p "$HOME/.ssh"
  if [[ -L $key || -L $key.pub ]]; then echo SSH_KEY_PATH_CHECK; exit 1; fi
  if [[ ! -e $key && ! -e $key.pub ]]; then
    ssh-keygen -t ed25519 -a 64 -f "$key" -C act-ocr-vdi
  fi
  [[ -s $key && -s $key.pub ]] || { echo SSH_KEY_PAIR_INCOMPLETE; exit 1; }
  IFS=" " read -r kind data label < "$key.pub"
  [[ $kind == ssh-ed25519 && $label == act-ocr-vdi ]] || { echo SSH_PUBLIC_KEY_INVALID; exit 1; }
  actual=$(ssh-keygen -y -f "$key" | awk '{print $1, $2}')
  [[ $actual == "$kind $data" ]] || { echo SSH_KEY_MISMATCH; exit 1; }
  echo 'VDI user key:'
  ssh-keygen -lf "$key.pub"
  echo 'Saved host fingerprints (VDI):'
  for host in ocr.delta.local 10.77.95.68; do
    ssh-keygen -F "$host" -l -E sha256 || :
  done
  ssh -T -o "User=$user" -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -p 22 \
    -o FingerprintHash=sha256 -o StrictHostKeyChecking=ask -o UpdateHostKeys=no \
    -o ClearAllForwardings=yes -o ForwardAgent=no -o ControlPath=none -o ConnectTimeout=10 \
    -o BatchMode=no -o PreferredAuthentications=keyboard-interactive,password \
    -o PubkeyAuthentication=no ocr.delta.local 'set -eu
      umask 077
      IFS=" " read -r kind data label
      test "$kind" = ssh-ed25519 && test "$label" = act-ocr-vdi || exit 1
      printf "%s %s\n" "$kind" "$data" | ssh-keygen -lf - >/dev/null
      cd "$HOME"
      test ! -L .ssh
      mkdir -p .ssh
      file=.ssh/authorized_keys
      test ! -L "$file"
      if test -e "$file"; then
        test -f "$file"
        if grep -Fq -- "$data" "$file"; then echo SSH_KEY_PRESENT; exit 0
        else test "$?" -eq 1; fi
      fi
      printf "\n%s %s %s\n" "$kind" "$data" "$label" >> "$file"
      echo SSH_KEY_ADDED' <<< "$kind $data $label"
)
```

Ожидается `SSH_KEY_ADDED` или `SSH_KEY_PRESENT`. При повторе существующая пара используется без перезаписи. При `SSH_KEY_PAIR_INCOMPLETE` не удаляйте оставшийся файл. Закрытый ключ `act-ocr-vdi` остаётся на VDI.

При `Permission denied` проверьте имя пользователя Linux и доступный метод входа. Без рабочего способа аутентификации зарегистрировать новый ключ через SSH нельзя. Не меняйте sshd. Если вход недоступен, пропустите Б и выполните этап 0 для частичной сводки.

### Б. На время работы · проверка входа без пароля

В том же Git Bash снова введите имя Linux-пользователя. Если появится `Enter passphrase`, введите защитную фразу **ключа VDI**. Агент получает ключ на один час. Параметры подключения хранятся в текущем окне. Общий `~/.ssh/config` не изменяется.

```bash
set +x
ocr_prepare_ssh() {
  local user key="$HOME/.ssh/act-ocr-vdi" agent
  IFS= read -rp 'Linux user: ' user || return 1
  [[ $user =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]] || { echo SSH_USER_INVALID; return 1; }
  [[ -s $key && -s $key.pub && ! -L $key && ! -L $key.pub ]] || { echo SSH_KEY_PAIR_INCOMPLETE; return 1; }
  local rc=0
  ssh-add -l >/dev/null 2>&1 || rc=$?
  if (( rc == 2 )); then
    agent=$(ssh-agent -s) || return 1
    eval "$agent" >/dev/null || return 1
  fi
  ssh-add -t 3600 "$key" || return 1
  ocr_ssh=(-o "User=$user" -i "$key" -o IdentitiesOnly=yes -o PreferredAuthentications=publickey -o ControlPath=none)
  ssh "${ocr_ssh[@]}" -T -o ClearAllForwardings=yes -o ForwardAgent=no -o BatchMode=yes \
    -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ConnectTimeout=8 \
    -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -p 22 ocr.delta.local 'echo SSH_KEY_OK'
}
ocr_prepare_ssh || echo SSH_KEY_CHECK
```

Продолжайте в **этом же окне** после `SSH_KEY_OK`. При `SSH_KEY_CHECK` проверьте имя пользователя, отпечаток хоста и наличие ключа в агенте через `ssh-add -l`. После перезапуска Git Bash или истечения часа повторите Б. Чтобы выгрузить только этот ключ после работы, выполните `ssh-add -d "$HOME/.ssh/act-ocr-vdi.pub"` и `unset ocr_ssh`. Это не удаляет файлы и не отзывает доступ на ВМ.

## 0. Windows VDI · обследование до установки

Вставьте блок целиком в Git Bash. После подготовки Б используйте то же окно. Блок работает без запроса пароля (`BatchMode=yes`). SSH использует параметры из Б, а без них — профиль `ocr.delta.local` и по умолчанию имя текущего пользователя VDI. Нужен вход по ключу или через агент. При невозможности входа остальные проверки на VDI продолжатся. Ключ хоста автоматически не принимается.

Весь этап 0–0.8 выполняет только проверки чтения. Настройка SSH в блоке А выполняется отдельно, до обследования. Блок этапа 0 не устанавливает пакеты, не запускает сервисы или OCR, не применяет настройки, не читает секреты и не создаёт файлов отчёта. Вход SSH и запросы могут отражаться в штатном аудите. Проблема одной проверки не останавливает остальные.

**Результат остаётся на экране VDI.** Для GitHub достаточно чтения тега и вложений выпуска. Токен не нужен. Если в старой инструкции появился запрос токена, нажмите Enter без ввода. Уже полученную полную сводку можно разобрать внутри контура без повторного запуска.

```bash
(
  set +x +e +u +a
  trap - ERR
  export LC_ALL=C
  repo=oleg-belyanin/delta-act-processor
  tag=v2026.12.29.2
  asset="https://github.com/$repo/releases/download/$tag/act-processor-$tag.tar.gz"
  summary=()
  report() {
    case "$2" in OK|CHECK|UNKNOWN|MISSING|SKIP|TIMEOUT) ;; *) return ;; esac
    summary+=("$1=$2")
  }
  for tool in git ssh scp curl sha256sum awk mktemp; do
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
  if nslookup -timeout=3 -retry=1 ocr.delta.local </dev/null | tr -d '\r' | grep -Eq '(^|[[:space:]])10\.77\.95\.68[[:space:]]*$'; then
    report vdi_dns OK
  else report vdi_dns UNKNOWN; fi

  remote=''
  ssh_state=SKIP
  if command -v ssh >/dev/null; then
    remote=$("${timer[@]}" ssh "${ocr_ssh[@]}" -T -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
      -o UpdateHostKeys=no -o ConnectTimeout=8 -o ConnectionAttempts=1 \
      -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -o ForwardAgent=no \
      -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -p 22 ocr.delta.local 'bash --noprofile --norc -s' <<'VM'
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
  printf 'BEGIN_STAGE0\n'
  printf '%-26s%-26s%s\n' "${summary[@]}"
  printf 'END_STAGE0\n'
) 2>/dev/null || :
```

**До разбора результатов не переходите к установке.** При необходимости уточните результаты по этапу 0.1 ниже. В окне шириной от 80 символов сводка занимает 20 строк, включая маркеры. Для внутреннего протокола выделите текст от `BEGIN_STAGE0` до `END_STAGE0` включительно и выберите **Copy** в контекстном меню Git Bash. Не захватывайте приглашение оболочки и команды. Если копирование недоступно, разберите статусы прямо на экране. Не выносите из контура ни текст, ни снимки экрана.

Проверка `vdi_dns` относится только к имени OCR на VDI и носит справочный характер. Для SSH и SCP уже задан IP. До запуска nginx порт 443 должен быть свободен, проверяйте HTTPS на шаге 4.

Сначала проверьте `ssh_session`. При результате, отличном от `OK`, данные ВМ могут быть неполными. Затем разберите все поля со статусом, отличным от `OK`. Проблемы с доступом к модели учитывайте отдельно от готовности документации.

`OK` означает, что выполнен указанный тест. `CHECK` требует разбирательства, `UNKNOWN` — результат не установлен, `MISSING` — нет команды, `TIMEOUT` — истекло время, `SKIP` — нет доступа или не выполнена зависимость. Отчёт не содержит сырых ответов, логинов, адресов, имён контейнеров, путей или версий ПО на стенде.

- `release_tag` проверяет SHA-1, `archive` и `checksum` проверяют доступ по HEAD без скачивания. При блокировке HEAD потребуется проверка браузером. SSH идёт по закреплённому IP независимо от готовности DNS. `ssh_session=CHECK` возможен при неизвестном ключе хоста, отказе входа или обрыве связи.
- `cpu8` и `ram32` сверяют 8 логических CPU и минимум 31 ГиБ видимой памяти с учётом резерва ОС. `srv_space` проверяет 500 ГБ ёмкости. Ориентиры свободного места для первичного обследования — 5 ГиБ для /srv и Docker, 3 ГиБ для /tmp, 2 ГиБ для домашнего каталога. Это предварительные оценки. На общем разделе учитывайте суммарный расход.
- `free_*` означает свободный TCP-порт. `no_*` означает отсутствие соответствующего каталога, контейнеров, томов или образов выпуска. При обнаружении установки ничего не удаляйте. Проверки Docker обращаются к локальному демону только при активной службе. `sudo` показывает наличие утилиты. Проверки Ubuntu 24.04, Python 3.12, RAM и /srv ориентированы на штатный профиль. Для пилота на Debian 13 проверьте альтернативные пороги на шаге 1. Статусы CHECK для этих ориентиров сами по себе не блокируют пилот.
- Проверки PKI определяют видимость непустых файлов без чтения ключа. `gateway_401` ожидает HTTP 401 без авторизации при доверенном TLS. Проверка модели и её прав выполняется на шаге 5. Отсутствие доступа к модели не блокирует просмотр документации.

## 0.1. Windows VDI · уточнение результатов обследования

Если этап 0 уже пройден и требует уточнений, выполните только этот блок в том же окне Git Bash. При перезапуске окна или истечении времени действия ключа повторите Б, если используете выделенный ключ VDI. Блок 0.1 можно запускать отдельно. Он использует существующий доступ по SSH, не запрашивает sudo и не меняет настройки ВМ.

Проверка DNS использует системный резолвер Windows через PowerShell. Из GitHub читается только небольшой файл суммы для `v2026.12.29.2`. Токен не нужен. Если одна проверка завершится ошибкой, остальные продолжатся. Результат с версиями ПО и размерами ресурсов остаётся на экране VDI. Для внутреннего протокола копируйте только строки от `BEGIN_STAGE0_DETAIL` до `END_STAGE0_DETAIL` включительно. Не передавайте их за пределы контура.

```bash
(
  set +x +e +u +a
  trap - ERR
  export LC_ALL=C
  echo BEGIN_STAGE0_DETAIL
  dns_timer=() ssh_timer=()
  if [[ $(timeout --version </dev/null) == *coreutils* ]]; then
    dns_timer=(timeout -k 3 15)
    ssh_timer=(timeout -k 3 75)
  fi
  dns=$("${dns_timer[@]}" powershell.exe -NoProfile -NonInteractive -Command '
    try {
      $a = @([Net.Dns]::GetHostAddresses("ocr.delta.local") |
        Where-Object { $_.AddressFamily -eq "InterNetwork" } |
        ForEach-Object { $_.IPAddressToString })
      if ($a.Count -eq 1 -and $a[0] -eq "10.77.95.68") {"OK"} else {"CHECK"}
    } catch {"UNKNOWN"}')
  dns=${dns%$'\r'}
  case "$dns" in
    OK|CHECK|UNKNOWN) echo "VDI_DNS=$dns" ;;
    *) echo VDI_DNS=UNAVAILABLE ;;
  esac
  tag=v2026.12.29.2
  url="https://github.com/oleg-belyanin/delta-act-processor/releases/download/$tag"
  sum=c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db
  response=$(curl -q -fsSL --proto '=https' --proto-redir '=https' --max-redirs 5 \
    --connect-timeout 8 --max-time 30 --max-filesize 4096 -w '\n%{http_code}' \
    "$url/act-processor-$tag.tar.gz.sha256")
  rc=$?
  response=${response//$'\r\n'/$'\n'}
  code=${response##*$'\n'}
  [[ $code =~ ^[0-9]{3}$ ]] || code=000
  echo "CHECKSUM_GET=$code CURL_EXIT=$rc"
  if [[ $rc == 0 && $code == 200 ]]; then
    line=${response%$'\n'*}
    if [[ ${line%$'\n'} == "$sum  act-processor-$tag.tar.gz" ]]; then echo CHECKSUM_FILE=OK
    else echo CHECKSUM_FILE=MISMATCH; fi
  else echo CHECKSUM_FILE=UNKNOWN; fi

  remote=$("${ssh_timer[@]}" ssh "${ocr_ssh[@]}" -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UpdateHostKeys=no -o ForwardAgent=no -o ClearAllForwardings=yes \
    -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 \
    -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -p 22 ocr.delta.local \
    'bash --noprofile --norc -s' <<'VM'
set +x +e +u
export LC_ALL=C DOCKER_CONFIG=/proc
unset DOCKER_HOST DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
awk -F= '/^(ID|VERSION_ID)=/ {gsub(/"/,"",$2); print $1 "=" $2}' /etc/os-release
timeout 6 python3 -IBS --version
awk '/^MemTotal:/ {printf "RAM_GiB=%.2f\n",$2/1048576}' /proc/meminfo
timeout 6 df -B1 --output=size,avail /srv |
  awk 'NR==2 {printf "SRV_GB=%.2f FREE_GiB=%.2f\n",$1/1e9,$2/1073741824}'
if [[ -x /srv/act-pki ]]; then
  for f in server.crt server.key ca.pem; do
    if [[ -s /srv/act-pki/$f ]]; then echo "$f=PRESENT"; else echo "$f=CHECK"; fi
  done
else echo PKI_DIR=NOT_VISIBLE; fi
sock=/var/run/docker.sock
if [[ ! -S $sock ]]; then echo SOCKET=NOT_VISIBLE
elif [[ ! -w $sock ]]; then echo SOCKET=NO_WRITE
else echo SOCKET=WRITABLE; fi
timeout 6 docker --version | awk '$1=="Docker" && $2=="version" {sub(/,$/,"",$3); print "CLI=" $3}'
help=$(timeout 6 docker load --help)
if (( $? != 0 )); then echo PLATFORM=UNKNOWN
elif [[ $help == *--platform* ]]; then echo PLATFORM=YES
else echo PLATFORM=NO; fi
if timeout 6 systemctl is-active --quiet docker.service; then
  timeout 6 docker --host "unix://$sock" version \
    --format 'ENGINE={{.Server.Version}} API={{.Server.APIVersion}} CLIENT_API={{.Client.APIVersion}}' \
    || echo ENGINE=UNAVAILABLE
else echo ENGINE=SKIP; fi
VM
)
  rc=$?
  awk '
    { sub(/\r$/, "") }
    /^(ID|VERSION_ID|CLI)=[A-Za-z0-9._+-]+$/ ||
    /^Python [0-9]+\.[0-9]+\.[0-9]+$/ ||
    /^RAM_GiB=[0-9.]+$/ || /^SRV_GB=[0-9.]+ FREE_GiB=[0-9.]+$/ ||
    /^(server\.crt|server\.key|ca\.pem)=(PRESENT|CHECK)$/ || /^PKI_DIR=NOT_VISIBLE$/ ||
    /^SOCKET=(NOT_VISIBLE|NO_WRITE|WRITABLE)$/ || /^PLATFORM=(YES|NO|UNKNOWN)$/ ||
    /^ENGINE=(SKIP|UNAVAILABLE|[A-Za-z0-9._+-]+ API=[0-9.]+ CLIENT_API=[0-9.]+)$/ {
      if (length <= 100) print
    }' <<<"$remote"
  echo "SSH_EXIT=$rc"
  echo END_STAGE0_DETAIL
) 2>/dev/null || :
```

### Как читать результат

- `VDI_DNS=OK` означает, что Windows вернула один ожидаемый IPv4. При `CHECK` или `UNKNOWN` доступ по имени требует проверки. `UNAVAILABLE` означает, что PowerShell не дал результата. Значение справочное и не блокирует первый запуск. При неожиданном ответе не открывайте имя в браузере. На ВМ для шага 4 нужен `vm_ocr_dns=OK`, для шага 5 также `vm_gateway_dns=OK`.
- `CHECKSUM_GET=200`, `CURL_EXIT=0` и `CHECKSUM_FILE=OK` подтверждают чтение файла суммы и совпадение с выпуском. Тег и сам архив проверяются отдельно. `CURL_EXIT=28` означает таймаут. При разовом таймауте повторите блок 0.1. При `MISMATCH` остановитесь. Если GET не проходит, в штатном браузере VDI откройте `https://github.com/oleg-belyanin/delta-act-processor/releases/tag/v2026.12.29.2` и проверьте доступ к вложению `act-processor-v2026.12.29.2.tar.gz.sha256`. Не обходите прокси или проверку TLS. Доступ через браузер сам по себе не подтверждает доступ из Git Bash.
- `SSH_EXIT=0` означает завершение SSH-сеанса. При другом коде данные ВМ могут быть неполными. Отсутствие строки не подтверждает успешную проверку. Сопоставьте ID и версию ОС, Python, видимую память и раздел `/srv` с ориентирами этапа 0. `SRV_GB` показывает полную ёмкость в ГБ, `FREE_GiB` — свободное место в ГиБ.
- `PKI_DIR=NOT_VISIBLE` означает, что каталог отсутствует или недоступен. `PRESENT` подтверждает только наличие непустого файла. Для доверенного HTTPS OCR нужны `server.crt` и `server.key`, для проверки модели дополнительно `ca.pem`.
- `SOCKET=NO_WRITE` означает отсутствие права записи в системный сокет Docker в текущей сессии. `WRITABLE` само по себе не доказывает доступность движка. При `ENGINE=UNAVAILABLE` запрос версии не прошёл. `ENGINE=SKIP` означает, что активность службы не подтверждена. Не меняйте права на сокет. До проверки доступа статусы `CHECK` для контейнеров, образов и томов не доказывают их наличие.
- Для `docker load --platform` нужны `PLATFORM=YES` и версия API не ниже 1.48 у движка (`API`) и клиента (`CLIENT_API`). При `PLATFORM=NO` для Docker 26.1.5 с API 1.45 применим отдельный режим шага 3. Одной проверки `vm_engine25` недостаточно.

## 0.2. Windows VDI · доступ к выпуску и шлюзу

При таймауте GitHub или отсутствии curl на ВМ выполните этот блок в окне Git Bash после Б. На VDI он читает страницу выпуска и файл суммы, считает перенаправления. На ВМ Python проверяет шлюз без ключа и без переходов на другие адреса. Блок не требует sudo. Сводка остаётся на экране VDI.

```bash
(
  set +x +e +u
  trap - ERR
  echo BEGIN_STAGE0_NETWORK
  tag=v2026.12.29.2
  base=https://github.com/oleg-belyanin/delta-act-processor/releases
  probe_get() {
    local result rc
    result=$(curl -q -sL --proto '=https' --proto-redir '=https' --max-redirs 5 \
      --connect-timeout 8 --max-time 25 --max-filesize 2097152 -o /dev/null \
      -w '%{http_code} %{num_redirects}' "$2")
    rc=$?
    if [[ $result =~ ^([0-9]{3})\ ([0-9]+)$ ]]; then
      echo "$1=${BASH_REMATCH[1]} REDIRECTS=${BASH_REMATCH[2]} CURL_EXIT=$rc"
    else echo "$1=UNKNOWN CURL_EXIT=$rc"; fi
  }
  probe_get RELEASE_PAGE "$base/tag/$tag"
  probe_get RELEASE_SUM "$base/download/$tag/act-processor-$tag.tar.gz.sha256"
  timer=()
  if [[ $(timeout --version </dev/null) == *coreutils* ]]; then timer=(timeout -k 3 35); fi
  result=$("${timer[@]}" ssh "${ocr_ssh[@]}" -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UpdateHostKeys=no -o ForwardAgent=no -o ClearAllForwardings=yes \
    -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 \
    -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -p 22 ocr.delta.local \
    'timeout 18 python3 -IBS -' <<'PY'
import http.client, os, socket, ssl
ca = "/srv/act-pki/ca.pem"
try:
    ctx = ssl.create_default_context(cafile=ca if os.access(ca, os.R_OK) else None)
    conn = http.client.HTTPSConnection("llmgate.delta.local", 8443, timeout=8, context=ctx)
    conn.request("GET", "/v1/models")
    print(conn.getresponse().status)
    conn.close()
except ssl.SSLError:
    print("TLS")
except socket.gaierror:
    print("DNS")
except TimeoutError:
    print("TIMEOUT")
except (OSError, http.client.HTTPException):
    print("CHECK")
PY
)
  rc=$?
  result=${result%$'\r'}
  if (( rc == 0 )) && [[ $result =~ ^([0-9]{3}|TLS|DNS|TIMEOUT|CHECK)$ ]]; then
    echo "GATEWAY_NO_KEY=$result"
  else echo GATEWAY_NO_KEY=UNKNOWN; fi
  echo "SSH_EXIT=$rc"
  echo END_STAGE0_NETWORK
) 2>/dev/null || :
```

- Для обоих GET ожидаются `200` и `CURL_EXIT=0`. Если таймаут происходит после перенаправления (`REDIRECTS` больше нуля), начальный узел ответил. Ноль переходов при таймауте не доказывает ошибку DNS. Проверьте в штатном браузере VDI страницу выпуска и доступ к файлу суммы из 0.1. Запишите внутри контура отдельно доступность страницы и вложения. Не меняйте прокси. До проверки тега, имени файла и SHA-256 по шагам 1–2 перенос запрещён.
- `GATEWAY_NO_KEY=401` подтверждает HTTPS и отказ без ключа. Если `ca.pem` недоступен, используется системное доверие ВМ. `DNS` относится к шлюзу на ВМ, `TLS` к защищённому соединению, `CHECK` к другим ошибкам. При `SSH_EXIT` отличном от нуля результат не подтверждён. Непроверенный шлюз задерживает шаг 5, документацию можно проверять отдельно.

## 0.3. Linux ВМ · уточнение PKI и Docker с sudo

Сертификат и ключ предприятия в выпуск не входят. `PKI_DIR=NOT_VISIBLE` не доказывает отсутствие сертификата. Если каталог PKI не виден, требуется проверить сертификат или `ENGINE=UNAVAILABLE`, выполните этот этап только при наличии полномочий sudo. В том же Git Bash после Б откройте интерактивный SSH-сеанс.

```bash
ssh "${ocr_ssh[@]}" -t -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o UpdateHostKeys=no -o ForwardAgent=no -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local \
  -o ConnectTimeout=8 -p 22 ocr.delta.local
```

**Только после входа на Linux ВМ** вставьте блок целиком в Bash. Пароль sudo вводите только в штатном приглашении. Для одного блока чтения используется `sudo -N` без продления авторизации. Если версия sudo не поддерживает этот параметр или запуск Bash через sudo запрещён, зафиксируйте `SUDO=UNKNOWN`. Не меняйте права или политику sudo. Штатный аудит SSH и sudo сохраняется. Закрытый ключ проверяется только на наличие и размер. Результаты между маркерами остаются внутри контура.

```bash
(
  set +x +e +u
  trap - ERR
  echo BEGIN_STAGE0_PRIV
  sudo -N -- /bin/bash --noprofile --norc -s <<'READ_ONLY' || echo SUDO=UNKNOWN
  export LC_ALL=C
  exec 2>/dev/null
  check_file() {
    if test -f "$1" && test -s "$1"; then echo PRESENT
    elif test ! -e "$1"; then echo MISSING
    else echo CHECK; fi
  }
  crt=/srv/act-pki/server.crt
  cert=$(check_file "$crt")
  echo "CERT=$cert KEY=$(check_file /srv/act-pki/server.key) CA=$(check_file /srv/act-pki/ca.pem)"
  if [[ $cert == PRESENT ]]; then
    if meta=$(openssl x509 -in "$crt" -noout -startdate -enddate -ext subjectAltName); then
      start=$(date -u -d "$(awk -F= '/^notBefore=/{print $2}' <<<"$meta")" +%s)
      end=$(date -u -d "$(awk -F= '/^notAfter=/{print $2}' <<<"$meta")" +%s)
      now=$(date -u +%s)
      if [[ $meta == *notBefore=* && $meta == *notAfter=* && -n $start && -n $end ]] &&
         (( start <= now && now < end )); then echo CERT_TIME=OK
      else echo CERT_TIME=CHECK; fi
      if grep -Eq '(^|[ ,])DNS:ocr\.delta\.local(,|$)' <<<"$meta"; then echo SAN_DNS=OK
      else echo SAN_DNS=CHECK; fi
      if grep -Eq '(^|[ ,])IP Address:10\.77\.95\.68(,|$)' <<<"$meta"; then echo SAN_IP=OK
      else echo SAN_IP=CHECK; fi
      if openssl verify -purpose sslserver -untrusted "$crt" "$crt" >/dev/null; then
        echo VM_CHAIN=OK
      else echo VM_CHAIN=CHECK; fi
    else echo CERT_PARSE=UNKNOWN; fi
  fi
  if timeout 5 systemctl is-active --quiet docker.service; then
    dock() { timeout 8 docker --host unix:///var/run/docker.sock "$@"; }
    ver=$(dock version --format '{{.Server.Version}} {{.Server.APIVersion}} {{.Client.APIVersion}}')
    if [[ $? == 0 && $ver =~ ^([[:alnum:].+_-]+)\ ([0-9.]+)\ ([0-9.]+)$ ]]; then
      echo "SUDO_ENGINE=${BASH_REMATCH[1]} API=${BASH_REMATCH[2]} CLIENT_API=${BASH_REMATCH[3]}"
    else echo SUDO_ENGINE=UNKNOWN; fi
    compose=$(dock compose version --short)
    if [[ $? == 0 && $compose =~ ^v?[0-9]+\.[0-9]+[[:alnum:].+_-]*$ ]]; then echo "SUDO_COMPOSE=$compose"
    else echo SUDO_COMPOSE=UNKNOWN; fi
    root=$(dock info --format '{{.DockerRootDir}}')
    if [[ $? == 0 && $root == /* ]] && free=$(timeout 8 df -B1 --output=avail -- "$root"); then
      awk 'NR==2 && $1~/^[0-9]+$/ {printf "DOCKER_FREE_GiB=%.2f\n",$1/1073741824}' <<<"$free"
    else echo DOCKER_FREE_GiB=UNKNOWN; fi
    empty() {
      local ids
      if ! ids=$(dock "${@:2}"); then echo "$1=UNKNOWN"
      elif [[ -n $ids ]]; then echo "$1=FOUND"
      else echo "$1=NONE"; fi
    }
    filter=label=com.docker.compose.project=act-first
    empty CONTAINERS ps -aq --filter "$filter"
    empty VOLUMES volume ls -q --filter "$filter"
    empty IMAGES image ls -q --filter 'reference=act-processor-*:v2026.12.29.2'
  else echo SUDO_ENGINE=SKIP; fi
READ_ONLY
  echo END_STAGE0_PRIV
)
```

- Для доверенного HTTPS нужны `CERT=PRESENT KEY=PRESENT`, действующий срок, оба SAN и доверенная цепочка. `CA` относится к шагу 5. `MISSING` означает отсутствие файла по указанному пути, `CHECK` и `UNKNOWN` требуют уточнения. При отсутствии OpenSSL или отказе sudo проверка сертификата не подтверждена. Проверка не доказывает соответствие ключа сертификату или доверие браузера. Если оба файла OCR отсутствуют, доступен HTTP по шагу 4.А. При неполной или некорректной паре не устанавливайте её. Проверка работающего nginx обязательна на шаге 4. Самоподписанный сертификат nginx первичную приёмку не проходит.
- `SUDO_ENGINE` и `SUDO_COMPOSE` относятся только к sudo. Сопоставьте API и `PLATFORM` с требованиями 0.1. Проверьте свободное место и три `NONE`. При `FOUND` ничего не удаляйте. Пропущенные строки и отказ sudo не означают, что объектов нет. Если Docker доступен только с sudo, подтвердите полномочия на шаге 1. Не меняйте права на сокет или группы.
- Завершите SSH-сеанс командой `exit`. **Остановитесь до разбора результатов.** Повторите затронутые проверки после устранения препятствий. Для документации по HTTP нужны доступ к поставке, совместимая ВМ и Docker, права запуска и ограниченный сетевой доступ к 18080. Не ждите разрешения имени OCR на VDI или выдачи ключа модели.

## 0.4. Windows VDI · корпоративный УЦ

В Git Bash на VDI выполните блок целиком. Он проверит утилиты, хранилища доверенных корневых и промежуточных сертификатов Windows и публикацию УЦ в Active Directory. Запрос на выпуск не создаётся. Команды не меняют хранилища, не экспортируют сертификаты и не выводят список УЦ. Сводка остаётся на экране VDI.

```bash
(
  set +x +e +u
  trap - ERR
  echo BEGIN_PKI_DISCOVERY
  for x in certutil.exe certreq.exe powershell.exe; do
    if command -v "$x" >/dev/null; then echo "$x=OK"; else echo "$x=MISSING"; fi
  done
  timer=()
  if [[ $(timeout --version </dev/null) == *coreutils* ]]; then timer=(timeout -k 3 25); fi
  stores=$(MSYS2_ARG_CONV_EXCL='*' "${timer[@]}" powershell.exe -NoProfile -NonInteractive -Command '
    $ErrorActionPreference = "Stop"
    $now = Get-Date
    foreach ($scope in "LocalMachine","CurrentUser") {
      foreach ($store in "Root","CA") {
        try {
          $certs = @(Get-ChildItem -LiteralPath "Cert:\$scope\$store" | Where-Object {
            $_.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -eq "delta-AUS-CA"
          })
          $valid = @($certs | Where-Object { $_.NotBefore -le $now -and $now -lt $_.NotAfter })
          if ($valid.Count) { $s = "FOUND_VALID" }
          elseif ($certs.Count) { $s = "OUT_OF_DATE" }
          else { $s = "NOT_FOUND" }
        } catch { $s = "UNKNOWN" }
        "${scope}_${store}=$s"
      }
    }')
  rc=$?
  for name in LocalMachine_Root LocalMachine_CA CurrentUser_Root CurrentUser_CA; do
    state=UNKNOWN
    while IFS= read -r line; do
      line=${line%$'\r'}
      if [[ $rc == 0 && $line == "$name="* ]]; then
        case ${line#*=} in FOUND_VALID|OUT_OF_DATE|NOT_FOUND) state=${line#*=} ;; esac
      fi
    done <<<"$stores"
    echo "$name=$state"
  done
  if (( ${#timer[@]} == 0 )); then echo AD_CA=SKIP
  else
    result=$("${timer[@]}" certutil.exe -ADCA delta-AUS-CA </dev/null)
    case $? in
      0) if [[ $result == *delta-AUS-CA* ]]; then echo AD_CA=FOUND; else echo AD_CA=UNKNOWN; fi ;;
      124|137) echo AD_CA=TIMEOUT ;;
      *) echo AD_CA=UNKNOWN ;;
    esac
  fi
  echo END_PKI_DISCOVERY
) 2>/dev/null || :
```

`FOUND_VALID` означает совпадение имени и действующий срок хотя бы одного сертификата. `Root` и `CA` показывают разные хранилища. `OUT_OF_DATE` означает, что все найденные сертификаты вне срока действия. `NOT_FOUND` относится только к указанному хранилищу. `AD_CA=FOUND` означает совпадение имени в ответе каталога. `SKIP` означает отсутствие GNU timeout. Сведения о шаблоне, доступ к службе выдачи, разрешение на оба SAN и цепочку конкретного сервера проверяют при выпуске. По одному имени корень в доверенные не добавляйте. Если корпоративный сертификат пока не выдан, используйте HTTP на шаге 4.

## 0.5. Windows VDI → ВМ · уточнение TLS шлюза

После выхода из SSH на этапе 0.3 выполните этот блок в окне Git Bash с настроенным ключом из Б. На ВМ проверяются свободный порт первого запуска и HTTPS шлюза без ключа, без переходов на другие адреса и без sudo. Первый запрос использует системное доверие, второй — только доступный файл УЦ. Результат остаётся внутри контура. Свободный порт 18080 нужен только до запуска nginx. При повторе на шаге 5 порт уже занят запущенным nginx.

```bash
(
  set +x +e +u
  trap - ERR
  echo BEGIN_GATEWAY_TLS
  timer=()
  if [[ $(timeout --version </dev/null) == *coreutils* ]]; then timer=(timeout -k 3 55); fi
  result=$("${timer[@]}" ssh "${ocr_ssh[@]}" -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UpdateHostKeys=no -o ForwardAgent=no -o ClearAllForwardings=yes \
    -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 \
    -o ServerAliveInterval=5 -o ServerAliveCountMax=2 -p 22 ocr.delta.local \
    'timeout 40 python3 -IBS -' <<'PY'
import http.client, socket, ssl, subprocess

try:
    ports = subprocess.check_output(["ss", "-H", "-lnt", "sport = :18080"], timeout=4)
    print("PORT_18080=" + ("BUSY" if ports.strip() else "FREE"))
except (OSError, subprocess.SubprocessError):
    print("PORT_18080=UNKNOWN")

def probe(cafile):
    try:
        ctx = ssl.create_default_context(cafile=cafile)
    except (OSError, ValueError):
        return "CA_UNAVAILABLE"
    try:
        c = http.client.HTTPSConnection("llmgate.delta.local", 8443, context=ctx, timeout=6)
        try:
            c.request("GET", "/v1/models")
            return "HTTP_" + str(c.getresponse().status)
        finally:
            c.close()
    except ssl.SSLCertVerificationError as exc:
        return "VERIFY_" + str(exc.verify_code)
    except ssl.SSLError:
        return "TLS_ERROR"
    except socket.gaierror:
        return "DNS_ERROR"
    except TimeoutError:
        return "TIMEOUT"
    except (OSError, http.client.HTTPException):
        return "CONNECT_ERROR"

print("SYSTEM=" + probe(None), flush=True)
print("FILE=" + probe("/srv/act-pki/ca.pem"))
PY
)
  rc=$?
  awk '{sub(/\r$/, "")}
    /^PORT_18080=(FREE|BUSY|UNKNOWN)$/ ||
    /^(SYSTEM|FILE)=(HTTP_[0-9][0-9][0-9]|VERIFY_[0-9]+|CA_UNAVAILABLE|TLS_ERROR|DNS_ERROR|TIMEOUT|CONNECT_ERROR)$/ {
      if (length < 40) print
    }' <<<"$result"
  echo "SSH_EXIT=$rc"
  echo END_GATEWAY_TLS
) 2>/dev/null || :
```

- До первого запуска нужен `PORT_18080=FREE`. При `BUSY` ничего не останавливайте. При неполном выводе или `SSH_EXIT` отличном от нуля повторите проверку.
- `HTTP_401` означает, что соответствующая проверка TLS прошла и шлюз отклонил запрос без ключа. Для шага 5 нужен проверенный файл УЦ шлюза. `CA_UNAVAILABLE` означает отсутствие доступа к УЦ или ошибку его загрузки.
- `VERIFY_18` обычно указывает на самоподписанный сертификат сервера, `VERIFY_19` — на недоверенную самоподписанную цепочку, `VERIFY_20` или `VERIFY_21` — на проблему построения цепочки, `VERIFY_9` или `VERIFY_10` — на срок действия, `VERIFY_62` — на несовпадение имени. `TLS_ERROR` означает другую ошибку TLS. Сохраните только статус и код во внутреннем протоколе. Не добавляйте предъявленный сервером сертификат в доверенные автоматически. При ошибке шлюза можно проверять документацию, переключение LiteLLM на HTTP запрещено.

## 0.6. Windows VDI → ВМ · проверка цепочки LiteLLM с корпоративным УЦ

Если уже выполнены 0–0.5, начните здесь. Вставьте блок целиком в Git Bash после Б. При истечении времени действия ключа повторите Б. Проверка использует только системное хранилище доверенных корней Windows `LocalMachine\Root`. При нескольких действующих кандидатах выбор автоматически не делается.

На ВМ по SSH через стандартный ввод передаётся только открытый сертификат УЦ, без закрытого ключа. Он используется в памяти одного процесса Python. Ничего не сохраняется в файлы и не устанавливается в доверенные хранилища. Запрос к шлюзу выполняется по HTTPS без ключа после проверки цепочки и имени. Не включайте трассировку. На экране оставьте только сводку внутри контура.

```bash
(
  set +x +e +u +a
  trap - ERR
  echo BEGIN_GATEWAY_CA
  if [[ $(timeout --version </dev/null) != *coreutils* ]]; then
    echo ROOT=NO_TIMER
  else
    cert=$(MSYS2_ARG_CONV_EXCL='*' timeout -k 3 25 powershell.exe -NoProfile -NonInteractive -Command "$(cat <<'PS'
$ErrorActionPreference = 'Stop'
$now = Get-Date
$roots = @(Get-ChildItem -LiteralPath 'Cert:\LocalMachine\Root' | Where-Object {
  $_.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -eq 'delta-AUS-CA' -and
  $_.NotBefore -le $now -and $now -lt $_.NotAfter -and
  $_.Subject -eq $_.Issuer -and
  $_.Extensions['2.5.29.19'].CertificateAuthority
})
if ($roots.Count -eq 1) { [Convert]::ToBase64String($roots[0].RawData) }
elseif ($roots.Count -eq 0) { 'NO_MATCH' }
else { 'AMBIGUOUS' }
PS
)" </dev/null)
    rc=$?
    cert=${cert%$'\r'}
    if (( rc == 124 || rc == 137 )); then echo ROOT=TIMEOUT
    elif (( rc != 0 )); then echo ROOT=UNAVAILABLE
    elif [[ $cert == NO_MATCH || $cert == AMBIGUOUS ]]; then echo "ROOT=$cert"
    elif [[ ${#cert} -le 32768 && $cert =~ ^MI[A-Za-z0-9+/]+=*$ ]]; then
      echo ROOT=UNIQUE
      probe=$(cat <<'PY'
import base64, http.client, socket, ssl, sys

def check():
    try:
        der = base64.b64decode(sys.stdin.buffer.read().strip(), validate=True)
        ctx = ssl.create_default_context(cadata=der)
        ctx.hostname_checks_common_name = False
    except (ValueError, ssl.SSLError):
        return "CA_ERROR"
    try:
        c = http.client.HTTPSConnection("llmgate.delta.local", 8443, context=ctx, timeout=7)
        try:
            c.connect()
            issuer = c.sock.getpeercert().get("issuer", ())
            names = [s for rdn in issuer for k, s in rdn if k == "commonName"]
            direct = any(s.casefold() == "delta-aus-ca" for s in names)
            print("ISSUER_CN=" + ("MATCH" if direct else "OTHER" if names else "UNKNOWN"), flush=True)
            c.request("GET", "/v1/models")
            return "HTTP_" + str(c.getresponse().status)
        finally:
            c.close()
    except ssl.SSLCertVerificationError as exc:
        return "VERIFY_" + str(exc.verify_code)
    except ssl.SSLError:
        return "TLS_ERROR"
    except socket.gaierror:
        return "DNS_ERROR"
    except TimeoutError:
        return "TIMEOUT"
    except (OSError, http.client.HTTPException):
        return "CONNECT_ERROR"

print("CORP_CA=" + check())
PY
)
      result=$(printf '%s\n' "$cert" | timeout -k 3 40 ssh "${ocr_ssh[@]}" -T \
        -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
        -o ForwardAgent=no -o ClearAllForwardings=yes -o Hostname=10.77.95.68 \
        -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 -o ServerAliveInterval=5 \
        -o ServerAliveCountMax=2 -p 22 ocr.delta.local "timeout 25 python3 -IBS -c '$probe'")
      rc=$?
      if (( rc == 0 )); then
        awk '{sub(/\r$/, "")}
          /^ISSUER_CN=(MATCH|OTHER|UNKNOWN)$/ ||
          /^CORP_CA=(HTTP_[0-9][0-9][0-9]|VERIFY_[0-9]+|CA_ERROR|TLS_ERROR|DNS_ERROR|TIMEOUT|CONNECT_ERROR)$/ {
            if (length < 40) print
          }' <<<"$result"
      fi
      echo "SSH_EXIT=$rc"
    else echo ROOT=UNAVAILABLE; fi
    unset cert
  fi
  echo END_GATEWAY_CA
) 2>/dev/null || :
```

- `ROOT=UNIQUE`, `SSH_EXIT=0`, строка `ISSUER_CN` и `CORP_CA=HTTP_401` подтверждают проверку имени и цепочки с единственным выбранным корнем и ожидаемый отказ без ключа. `MATCH` означает совпадение имени непосредственного издателя. `OTHER` возможен при промежуточном УЦ. Доверие определяет проверка цепочки. При другом HTTP-коде разберите ответ шлюза до шага 5.
- При `VERIFY_…` используйте расшифровку из 0.5. Пока TLS не подтверждён, имя издателя не выводится. `CA_ERROR` означает ошибку загрузки открытого сертификата. `NO_MATCH`, `AMBIGUOUS`, отсутствие GNU timeout, сбой PowerShell или SSH оставляют проверку неподтверждённой. Не выбирайте первый из нескольких корней и не импортируйте сертификат из ответа шлюза.
- Если с корпоративным корнем получен 401, а системная проверка не прошла, для шага 5 остаётся подготовить доверенный файл `/srv/act-pki/ca.pem` внутри контура и подтвердить `FILE=HTTP_401` повтором 0.5. Этот блок файл не создаёт. Выполните 0.7 и 0.8 при любом результате. Установка корня выполняется только на шаге 5.А.

## 0.7. Windows VDI · служба выдачи и шаблон сертификата OCR

Выполните независимо от результата 0.6 в Git Bash на VDI. SSH не нужен. Блок читает запись службы выдачи `delta-AUS-CA` в Active Directory, получает адрес из этой записи и проверяет интерфейс запросов и доступ к списку шаблонов. Используется текущий вход Windows. Заявка и ключи не создаются. Адрес службы, список шаблонов и ответы утилит на экран не выводятся.

```bash
(
  set +x +e +u +a
  trap - ERR
  echo BEGIN_OCR_ENROLLMENT
  if [[ $(timeout --version </dev/null) != *coreutils* ]]; then
    echo DIRECTORY=NO_TIMER
  else
    result=$(MSYS2_ARG_CONV_EXCL='*' timeout -k 3 45 powershell.exe -NoProfile -NonInteractive -Command "$(cat <<'PS'
$ErrorActionPreference = 'Stop'
$ca = 'delta-AUS-CA'
try {
  $rootDse = [ADSI]'LDAP://RootDSE'
  $cfg = [string]$rootDse.Properties['configurationNamingContext'][0]
  if (-not $cfg) { throw 'Directory' }
  $dn = 'CN=' + $ca + ',CN=Enrollment Services,CN=Public Key Services,CN=Services,' + $cfg
  $entry = [ADSI]('LDAP://' + $dn)
  $entry.RefreshCache([string[]]@('dNSHostName','certificateTemplates'))
  $dns = [string]$entry.Properties['dNSHostName'].Value
  if ($dns -notmatch '^[a-z0-9][a-z0-9.-]*[a-z0-9]$') { throw 'Hostname' }
  $target = $dns + '\' + $ca
  'DIRECTORY=OK'
  $published = @($entry.Properties['certificateTemplates'])
  if (-not $published.Count) { 'WEB_SERVER=UNKNOWN' }
  elseif ($published -contains 'WebServer') { 'WEB_SERVER=PUBLISHED' }
  else { 'WEB_SERVER=NOT_LISTED' }
} catch { 'DIRECTORY=UNKNOWN'; exit 0 }
try {
  & certutil.exe -config $target -ping 8 *> $null
  if ($LASTEXITCODE -eq 0) { 'CA_PING=OK' } else { 'CA_PING=CHECK' }
} catch { 'CA_PING=UNKNOWN' }
try {
  & certutil.exe -config $target -CATemplates *> $null
  if ($LASTEXITCODE -eq 0) { 'CA_TEMPLATES=OK' } else { 'CA_TEMPLATES=CHECK' }
} catch { 'CA_TEMPLATES=UNKNOWN' }
PS
)" </dev/null)
    rc=$?
    awk '{sub(/\r$/, "")}
      /^DIRECTORY=(OK|UNKNOWN)$/ ||
      /^WEB_SERVER=(PUBLISHED|NOT_LISTED|UNKNOWN)$/ ||
      /^CA_(PING|TEMPLATES)=(OK|CHECK|UNKNOWN)$/ {print}' <<<"$result"
    echo "PROBE_EXIT=$rc"
  fi
  echo END_OCR_ENROLLMENT
) 2>/dev/null || :
```

- При `PROBE_EXIT=0` оцените каждую строку. `DIRECTORY=OK` подтверждает получение адреса службы. `CA_PING=OK` подтверждает отклик интерфейса выдачи. `CA_TEMPLATES=OK` означает успешное выполнение команды чтения шаблонов. Отсутствие записи службы возможно и при наличии сертификата корневого УЦ в Windows.
- `WEB_SERVER=PUBLISHED` означает, что в каталоге для этого УЦ опубликован стандартный шаблон `WebServer`. `NOT_LISTED` не исключает корпоративного шаблона с другим именем. Права выдачи, назначение serverAuth, принятие SAN `DNS:ocr.delta.local` и `IP:10.77.95.68` проверяются при выпуске. По результатам диагностики не подавайте заявку.
- При `CHECK`, `UNKNOWN`, пропуске строки или ненулевом коде соответствующая проверка не подтверждена. Коды 124 и 137 указывают на таймаут. `NO_TIMER` означает отсутствие GNU timeout. Сохраните только строки между маркерами во внутреннем протоколе. Не выносите их из контура.

## 0.8. Windows VDI · поиск шаблонов для HTTPS OCR без подачи заявки

Если уже выполнены 0–0.7, начните здесь. Вставьте блок целиком в Git Bash на VDI. Нужен доступ к Active Directory под текущей учётной записью. SSH не нужен. Блок только читает каталог. Он сопоставляет шаблоны, опубликованные именно на `delta-AUS-CA`, с их свойствами, в том числе при `WEB_SERVER=NOT_LISTED`. На экран выводятся только счётчики и статусы.

```bash
(
  set +x +e +u +a
  trap - ERR
  echo BEGIN_OCR_TEMPLATES
  if [[ $(timeout --version </dev/null) != *coreutils* ]]; then
    echo DIRECTORY=NO_TIMER
  else
    result=$(MSYS2_ARG_CONV_EXCL='*' timeout -k 3 45 powershell.exe -NoProfile -NonInteractive -Command "$(cat <<'PS'
$ErrorActionPreference = 'Stop'
try {
  $cfg = [string]([ADSI]'LDAP://RootDSE').Properties['configurationNamingContext'][0]
  if (-not $cfg) { throw 'Directory' }
  $base = 'CN=Public Key Services,CN=Services,' + $cfg
  $ca = [ADSI]('LDAP://CN=delta-AUS-CA,CN=Enrollment Services,' + $base)
  $ca.RefreshCache([string[]]@('certificateTemplates'))
  $pending = @{}
  foreach ($name in $ca.Properties['certificateTemplates']) { $pending[[string]$name] = 1 }
  $total = $pending.Count
  if (-not $total) { throw 'Empty' }
  $folder = [ADSI]('LDAP://CN=Certificate Templates,' + $base)
  $query = [System.DirectoryServices.DirectorySearcher]::new($folder)
  $query.SearchScope = 'OneLevel'
  $query.Filter = '(objectClass=pKICertificateTemplate)'
  $query.PageSize = 250
  $fields = 'cn','pKIExtendedKeyUsage','msPKI-Certificate-Application-Policy','msPKI-Certificate-Name-Flag'
  foreach ($field in $fields) { [void]$query.PropertiesToLoad.Add($field) }
  $rows = $query.FindAll()
  $oid = '1.3.6.1.5.5.7.3.1'
  $servers = $candidates = $unknown = 0
  foreach ($row in $rows) {
    $p = $row.Properties
    $name = [string]$p['cn'][0]
    if (-not $pending.ContainsKey($name)) { continue }
    $pending.Remove($name)
    $eku = @($p['pkiextendedkeyusage'] | Where-Object { $_ })
    $app = @($p['mspki-certificate-application-policy'] | Where-Object { $_ })
    if ((-not $eku.Count -and -not $app.Count) -or
        ($eku.Count -and $app.Count -and (($eku -contains $oid) -ne ($app -contains $oid)))) {
      $unknown++
      continue
    }
    if ($eku -notcontains $oid -and $app -notcontains $oid) { continue }
    $servers++
    $flags = $p['mspki-certificate-name-flag']
    if ($null -eq $flags -or $flags.Count -ne 1) { $unknown++ }
    elseif (([int]$flags[0] -band 1) -ne 0) { $candidates++ }
  }
  $unknown += $pending.Count
  'DIRECTORY=OK'
  "PUBLISHED=$total"
  "SERVER_AUTH=$servers"
  "CSR_CANDIDATES=$candidates"
  "UNRESOLVED=$unknown"
} catch { 'DIRECTORY=UNKNOWN' }
finally {
  if ($rows -is [System.IDisposable]) { $rows.Dispose() }
  if ($query) { $query.Dispose() }
}
PS
)" </dev/null)
    rc=$?
    awk '{sub(/\r$/, "")}
      /^DIRECTORY=(OK|UNKNOWN)$/ ||
      /^(PUBLISHED|SERVER_AUTH|CSR_CANDIDATES|UNRESOLVED)=[0-9]+$/ {if (length < 32) print}' <<<"$result"
    echo "PROBE_EXIT=$rc"
  fi
  echo END_OCR_TEMPLATES
) 2>/dev/null || :
```

- При `DIRECTORY=OK` и `PROBE_EXIT=0` проверьте наличие всех четырёх счётчиков. `PUBLISHED` — сколько шаблонов указано у УЦ. `SERVER_AUTH` — сколько явно содержат назначение TLS-сервера в EKU или политиках приложения без противоречия между ними.
- `CSR_CANDIDATES` — сколько из них допускают указание субъекта в запросе. Значение больше нуля даёт кандидатов для 4.019. Право выдачи, требования согласования и принятие обоих SAN (`DNS:ocr.delta.local`, `IP:10.77.95.68`) ещё не подтверждены. Не подавайте заявку и не меняйте шаблоны.
- `UNRESOLVED` учитывает недоступные записи, неопределённые или противоречивые назначения и отсутствие флагов имени у серверных шаблонов. Ноль кандидатов означает, что этим способом подходящий профиль не подтверждён. При неполной сводке, ошибке или таймауте повторите 0.7 и 0.8.

**На этом этап 0 (4.015) закончен. Остановитесь для разбора.** Во внутреннем протоколе отметьте готовность к шагу 1, причины пропусков и препятствия для запуска. Отдельно укажите совместимость ВМ и Docker, способ доставки и права оператора. Кандидатов для сертификата OCR проверьте при выдаче в 4.019. На этапе 0 не создавайте файлы УЦ и не подавайте заявку. Для документации по HTTP сертификат OCR и подключение к LiteLLM можно отложить.

## После разбора этапа 0

Если `ssh_session` отличается от `OK`, проверьте профиль и доверие в Git Bash. Команды показывают локальные настройки, отпечатки уже известных открытых ключей и результат входа. Вывод остаётся на VDI. При отличающемся имени пользователя используйте блок Б или параметр `User` профиля `ocr.delta.local`.

```bash
ssh "${ocr_ssh[@]}" -G -o Hostname=10.77.95.68 -p 22 ocr.delta.local | awk '$1=="user" || $1=="hostname" || $1=="port"'
ssh-keygen -F ocr.delta.local -l
ssh "${ocr_ssh[@]}" -T -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no \
  -o ForwardAgent=no -o ConnectTimeout=8 -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local \
  -p 22 ocr.delta.local 'id -un && echo SSH_OK'
```

При отсутствии доверия к хосту или ключа вернитесь к разделу «Подготовка SSH» в начале инструкции. После успешного входа повторите этап 0.

Только для выпуска `v2026.12.29.2` используйте блок шага 3 из main. Он поддерживает Docker 26.1.5 и проверяет все архивы до первой загрузки. Встроенный в архив `--load-only` требует более нового API. Не удаляйте флаги из сценариев и не задавайте DOCKER_API_VERSION.

После проверки доступа на шаге 1 и допуска к переносу выполните шаги 2–4 для документации, затем 5–6 для процессора. При отсутствии ключа LiteLLM остановитесь после шага 4. Используйте только синтетические данные. На VDI нужны Git Bash и браузер, на Linux ВМ — Docker, Python и права на запуск контейнеров. В шагах 1–6 при ошибке остановитесь и зафиксируйте результат в разделе «Результаты шагов 1–6». Не включайте трассировку команд и не отключайте проверку TLS и SSH.

## 1. Windows VDI · Git Bash · проверка доступа

До подтверждения канала доставки и прав в 4.018 выполните только шаг 1. Не переносите архив на ВМ. При повторе перед установкой проверьте, что предыдущая попытка не оставила каталогов, контейнеров или томов. Используйте доверенную копию инструкции из main.

**Если Git и curl на VDI не читают GitHub**, в штатном браузере VDI откройте `https://github.com/oleg-belyanin/delta-act-processor/releases/tag/v2026.12.29.2`. Перейдите к коммиту тега, скопируйте полный SHA-1 из адреса страницы коммита. Скачайте из Assets ровно `act-processor-v2026.12.29.2.tar.gz` и `act-processor-v2026.12.29.2.tar.gz.sha256` в отдельную папку, без переименования. В Git Bash задайте путь к папке в формате `/c/Users/…` без кавычек и вставьте скопированный SHA-1. Используйте данные страницы выпуска. При невозможности сверить коммит или скачать оба файла остановитесь.

```bash
{
  IFS= read -rp 'Git Bash download directory: ' ocr_release_dir
  IFS= read -rp 'GitHub commit SHA-1: ' ocr_release_rev
}
```

При прямом доступе Git Bash к GitHub пропустите ввод выше. В этом режиме блок скачивает оба вложения во временный каталог VDI и удаляет свои копии при выходе. При переносе загрузка повторится. Для возврата к прямому доступу выполните `unset ocr_release_dir ocr_release_rev`. В обоих случаях выполните блок ниже в том же окне после подготовки SSH. На ВМ пароль sudo вводите только по штатному запросу. Для проверки места в каталоге Docker и доступа к службе в этом шаге запускается системный Python через sudo. Сокет Docker и группы не меняются.

```bash
(
  set -euo pipefail
  for x in ssh scp sha256sum awk; do command -v "$x" >/dev/null; done
  f=act-processor-v2026.12.29.2.tar.gz
  hash=c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db
  rev=f7a4de58d29ab39cdb885daf6d1ec003ea2963a6
  if [[ -v ocr_release_dir || -v ocr_release_rev ]]; then
    test -d "${ocr_release_dir:-}" || { echo DIR_ERROR; exit 1; }
    test "${ocr_release_rev:-}" = "$rev" || { echo TAG_MISMATCH; exit 1; }
    cd -- "$ocr_release_dir"
    result=BROWSER_RELEASE_OK
  else
    for x in git curl mktemp; do command -v "$x" >/dev/null; done
    url=https://github.com/oleg-belyanin/delta-act-processor
    tag=v2026.12.29.2
    refs=$(GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote --exit-code \
      "$url.git" "refs/tags/$tag" "refs/tags/$tag^{}")
    commit=$(awk -v t="refs/tags/$tag" '$2==t {a=$1} $2==t"^{}" {b=$1} END{print b?b:a}' <<<"$refs")
    test "$commit" = "$rev" || { echo TAG_MISMATCH; exit 1; }
    umask 077
    dir=$(mktemp -d)
    cd "$dir"
    trap 'rm -f -- "$f" "$f.sha256"; cd / && rmdir -- "$dir"' EXIT
    for asset in "$f.sha256" "$f"; do
      curl -q -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 1800 \
        -o "$asset" "$url/releases/download/$tag/$asset"
    done
    result=RELEASE_TAG_OK
  fi
  for asset in "$f" "$f.sha256"; do
    [[ -f $asset && ! -L $asset ]] || { echo ASSET_ERROR; exit 1; }
  done
  test "$(cat "$f.sha256")" = "$hash  $f" || { echo CHECKSUM_MISMATCH; exit 1; }
  printf '%s  %s\n' "$hash" "$f" | sha256sum -c -
  echo "$result"
  ssh "${ocr_ssh[@]}" -t -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UpdateHostKeys=no -o ForwardAgent=no -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local \
    -o ConnectTimeout=8 -p 22 ocr.delta.local "$(cat <<'REMOTE'
bash --noprofile --norc -se <<'PREFLIGHT'
set -euo pipefail
test "$(uname -sm)" = "Linux x86_64" || { echo ARCH_CHECK; exit 1; }
test "$(nproc)" -ge 8 || { echo CPU_CHECK; exit 1; }
test "$(timedatectl show -p NTPSynchronized --value)" = yes || { echo NTP_CHECK; exit 1; }
test "$(getent ahostsv4 ocr.delta.local | cut -d' ' -f1 | sort -u)" = 10.77.95.68 || { echo VM_OCR_DNS_CHECK; exit 1; }
echo VM_OCR_DNS_OK
for path in /srv/act-first /srv/act-processor "$HOME/act-inbox"; do
  [[ ! -e $path && ! -L $path ]] || { echo DIRECTORY_PRESENT; exit 1; }
done
ports=$(ss -H -lnt '( sport = :80 or sport = :443 or sport = :18080 )')
test -z "$ports" || { echo PORT_BUSY; exit 1; }
systemctl is-active --quiet docker.service
sudo -v
if [[ ! -w /var/run/docker.sock ]]; then
  env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin sudo -n -- docker --host unix:///var/run/docker.sock compose version --short >/dev/null
fi
sudo -n python3 -IBS - "$HOME" <<'PY'
import json, os, re, subprocess, sys
from pathlib import Path

def check(ok, error):
    if not ok:
        sys.exit(error)

def docker(*args):
    return subprocess.check_output(["docker", "--host", "unix:///var/run/docker.sock", *args],
                                   text=True, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}).strip()

osinfo = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
profile = (osinfo["ID"].strip('"'), osinfo["VERSION_ID"].strip('"'), sys.version_info[:2])
check(profile in (("debian", "13", (3, 13)), ("ubuntu", "24.04", (3, 12))), "OS_PYTHON_CHECK")
mem = {line.split(":")[0]: int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()}
check(mem["MemTotal"] >= 15 * 1024**2 and mem["MemAvailable"] >= 4 * 1024**2, "RAM_CHECK")
info = json.loads(docker("version", "--format", "{{json .}}"))
pair = [info[k] for k in ("Client", "Server")]
check(all((v["Os"], v["Arch"]) == ("linux", "amd64") for v in pair), "ENGINE_PLATFORM")
api = [tuple(map(int, v["ApiVersion"].split("."))) for v in pair]
if min(api) >= (1, 48) and "--platform" in docker("load", "--help"):
    print("LOAD_MODE=PLATFORM_FLAG")
else:
    check(api == [(1, 45)] * 2 and all(re.fullmatch(r"26\.1\.5(?:[+-].*)?", v["Version"]) for v in pair),
          "UNSUPPORTED_DOCKER")
    print("LOAD_MODE=SINGLE_AMD64")
compose = re.match(r"^v?(\d+)\.(\d+)", docker("compose", "version", "--short"))
check(compose and tuple(map(int, compose.groups())) >= (2, 20) and "--wait" in docker("compose", "up", "--help"),
      "COMPOSE_CHECK")
needed = {}
root = docker("info", "--format", "{{.DockerRootDir}}")
check(root.startswith("/"), "DOCKER_ROOT_CHECK")
for path, gib in ((sys.argv[1], 3), ("/srv", 2), ("/tmp", 1), (root, 8)):
    dev = os.stat(path).st_dev
    needed[dev] = needed.get(dev, 0) + gib
    fs = os.statvfs(path)
    check(fs.f_bavail * fs.f_frsize >= needed[dev] * 1024**3, "SPACE_CHECK")
label = "label=com.docker.compose.project=act-first"
check(not docker("ps", "-aq", "--filter", label) and not docker("volume", "ls", "-q", "--filter", label),
      "PROJECT_PRESENT")
print("PILOT_PROFILE_OK")
PY
echo PREFLIGHT_OK
PREFLIGHT
REMOTE
)"
)
```

Ожидаются `BROWSER_RELEASE_OK` либо `RELEASE_TAG_OK`, затем `VM_OCR_DNS_OK`, `LOAD_MODE=SINGLE_AMD64` для Docker 26.1.5 или `LOAD_MODE=PLATFORM_FLAG` при API ≥1.48, `PILOT_PROFILE_OK` и `PREFLIGHT_OK`. Отсутствие любой требуемой строки или ошибка блокирует перенос. На ВМ нужны Bash, sudo, tar, iproute2 и coreutils. curl на ВМ не требуется. Шаг 1 не загружает образы. Сохраните во внутреннем протоколе только статусы. Для 4.018 остановитесь здесь. При ошибке пути или суммы проверьте имена загрузок и коммит тега. При ошибке sudo не запускайте установку от root и не меняйте права на сокет.

Для синтетического пилота допустимы Debian 13 с Python 3.13 либо Ubuntu 24.04 с Python 3.12, x86_64, 8 vCPU, 16 ГБ RAM (видно от 15 ГиБ, доступно от 4 ГиБ), Compose ≥2.20 с `up --wait`. Резерв свободного места в ГиБ учитывается по файловым системам — 3 для домашнего каталога, 2 для /srv, 1 для /tmp и 8 для Docker. На общем разделе нужно 14 ГиБ. Выполняйте одно синтетическое задание за раз, максимум две страницы. Для штатного ввода по-прежнему нужны 32 ГБ RAM и SSD 500 ГБ.

Сеть должна разрешать VDI → GitHub и загрузку вложений Releases в окно передачи, VDI → ВМ по SSH 22, HTTP 18080 и HTTPS 443. На ВМ разрешены только согласованные клиенты, 80 для перенаправления, 443 для HTTPS и 18080 для HTTP API. Запрещены внешний интернет у runtime, публикация БД и внутренних портов приложения. Для первичной передачи GitLab, Harbor и Artifact Keeper не нужны.

## 2. Windows VDI · Git Bash · перенос

После допуска к переносу выполните блок в окне шага 1. При заданных переменных браузерного пути он повторно проверит SHA-1 и локальные файлы. Иначе он проверит тег через Git и скачает вложения по HTTPS. Исходники ZIP и tar.gz из раздела Source code не используются. При любой ошибке скачивания или сравнения передача не начинается.

```bash
(
  set -euo pipefail
  umask 077
  repo=oleg-belyanin/delta-act-processor
  v=v2026.12.29.2
  rev=f7a4de58d29ab39cdb885daf6d1ec003ea2963a6
  sum=c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db
  b="act-processor-$v.tar.gz"
  if [[ -v ocr_release_dir || -v ocr_release_rev ]]; then
    [[ ${ocr_release_rev:-} == "$rev" && -d ${ocr_release_dir:-} ]] || { echo TAG_OR_DIR_MISMATCH; exit 1; }
    cd -- "$ocr_release_dir"
    for f in "$b" "$b.sha256"; do [[ -f $f && ! -L $f ]]; done
  else
    refs=$(GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote --exit-code \
      "https://github.com/$repo.git" "refs/tags/$v" "refs/tags/$v^{}")
    commit=$(awk -v t="refs/tags/$v" '$2==t {a=$1} $2==t"^{}" {b=$1} END{print b?b:a}' <<<"$refs")
    [[ $commit == "$rev" ]] || { echo TAG_MISMATCH; exit 1; }
    work=$(mktemp -d)
    cd "$work"
    for f in "$b.sha256" "$b"; do
      curl -q -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 1800 \
        -o "$f" "https://github.com/$repo/releases/download/$v/$f"
    done
  fi
  [[ $(cat "$b.sha256") == "$sum  $b" ]] || { echo CHECKSUM_MISMATCH; exit 1; }
  printf '%s  %s\n' "$sum" "$b" | sha256sum -c -
  host=ocr.delta.local
  opts=("${ocr_ssh[@]}" -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ForwardAgent=no
        -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -o Port=22 -o ConnectTimeout=8)
  ssh "${opts[@]}" "$host" 'umask 077; mkdir act-inbox'
  scp "${opts[@]}" "./$b" "./$b.sha256" "$host:act-inbox/"
  echo "TRANSFER_OK $v $rev $sum"
)
```

Дождитесь `OK` и `TRANSFER_OK`. Если каталог `act-inbox` существует, команда `mkdir` остановит перенос без перезаписи. При обрыве проверьте уже доставленные файлы в начале шага 3. Не распаковывайте неполный архив.

## 3. Linux ВМ · проверка выпуска и запуск без модели

Откройте **второе окно** Git Bash. Если используете выделенный ключ VDI, повторите в этом окне блок Б и дождитесь `SSH_KEY_OK`. Затем подключитесь к ВМ.

```bash
ssh "${ocr_ssh[@]}" -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ForwardAgent=no \
  -o Hostname=10.77.95.68 -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 -p 22 ocr.delta.local
```

Следующие блоки Linux выполняйте в Bash этой SSH-сессии. Пароль sudo вводите только при штатном запросе. До распаковки проверяется целостность архива. Для HTTPS нужны SAN `ocr.delta.local` и `10.77.95.68`, соответствующий закрытый ключ и доверие к УЦ на ВМ и VDI. При отсутствии обоих файлов nginx создаст временный самоподписанный сертификат в собственном томе. Не добавляйте его в доверенные и не отключайте проверку TLS. До получения сертификата предприятия используйте HTTP. Секреты из Git не загружаются.

```bash
(
  set -euo pipefail
  cd "$HOME/act-inbox"
  v=v2026.12.29.2
  rev=f7a4de58d29ab39cdb885daf6d1ec003ea2963a6
  sum=c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db
  d="act-processor-$v"
  b="$PWD/$d.tar.gz"
  [[ $(cat "$b.sha256") == "$sum  $d.tar.gz" ]] || { echo CHECKSUM_MISMATCH; exit 1; }
  printf '%s  %s\n' "$sum" "$b" | sha256sum -c -
  test ! -e "$d"; test ! -L "$d"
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
  sudo -v
  python3 -IBS - "${b%.tar.gz}" "$rev" <<'PY'
import hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile
from contextlib import ExitStack
from pathlib import Path

VERSION = "v2026.12.29.2"
SUMS = "17e619912665092d9b630420d018e409ea6da4600153f3b850030b30da0cad15"
SERVICES = {"api": "api", "frontend": "frontend", "nginx": "nginx", "db": "postgres"}
HOST = "unix:///var/run/docker.sock"

def require(ok, reason):
    if not ok:
        raise SystemExit(reason)

def docker(*args, stream=None):
    cmd = ["docker", "--host", HOST, *args]
    if not os.access("/var/run/docker.sock", os.W_OK):
        cmd = ["sudo", "-n", "--", *cmd]
    return subprocess.check_output(cmd, stdin=stream or subprocess.DEVNULL,
                                   env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, text=True)

def mode():
    info = json.loads(docker("version", "--format", "{{json .}}"))
    api = []
    for item in (info["Client"], info["Server"]):
        require((item["Os"], item["Arch"]) == ("linux", "amd64"), "ENGINE_PLATFORM")
        api.append(tuple(map(int, item["ApiVersion"].split("."))))
    if min(api) >= (1, 48) and "--platform" in docker("load", "--help"):
        return ["--platform", "linux/amd64"]
    require(api == [(1, 45)] * 2 and all(re.fullmatch(r"26\.1\.5(?:[+-].*)?", info[k]["Version"])
            for k in ("Client", "Server")), "UNSUPPORTED_DOCKER")
    return []

def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()

def validate(stream, image):
    ref = image["reference"]
    with tarfile.open(fileobj=stream, mode="r:") as t:
        names = set()
        for member in t:
            require(member.name not in names and (member.isfile() or member.isdir())
                    and not member.name.startswith("/") and ".." not in Path(member.name).parts, "TAR_ENTRY")
            names.add(member.name)
        def read(name):
            with t.extractfile(name) as f:
                return json.load(f)
        def blob(desc, layer=False):
            digest = desc["digest"]
            require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "BLOB_NAME")
            path = "blobs/sha256/" + digest[7:]
            require(t.getmember(path).size == desc["size"], "BLOB_SIZE")
            with t.extractfile(path) as f:
                if layer:
                    require("sha256:" + hashlib.file_digest(f, "sha256").hexdigest() == digest, "LAYER_DIGEST")
                    return path
                raw = f.read()
                require(sha(raw) == digest, "BLOB_DIGEST")
                return json.loads(raw)
        records, entries = read("manifest.json"), read("index.json")["manifests"]
        require(len(records) == len(entries) == 1, "AMBIGUOUS_IMAGE")
        record, entry = records[0], entries[0]
        require(entry["mediaType"] == "application/vnd.oci.image.manifest.v1+json", "NESTED_INDEX")
        platform = {"os": "linux", "architecture": "amd64"}
        require(entry.get("platform", platform) == platform, "INDEX_PLATFORM")
        repo, tag = ref.split(":")
        require(record["RepoTags"] == [ref] and entry["annotations"]["io.containerd.image.name"] == "docker.io/library/" + ref
                and entry["annotations"]["org.opencontainers.image.ref.name"] == tag, "TAG_MISMATCH")
        repos = read("repositories")
        require(list(repos) == [repo] and list(repos[repo]) == [tag], "EXTRA_TAG")
        manifest = blob(entry)
        config = blob(manifest["config"])
        require(all(obj[k] == val for obj in (config, image) for k, val in platform.items())
                and not config.get("variant"), "FOREIGN_PLATFORM")
        require(manifest["config"]["digest"] == image["image_id"]
                and record["Config"] == "blobs/sha256/" + image["image_id"][7:], "CONFIG_DIGEST")
        layers = manifest["layers"]
        require(layers and all(x["mediaType"] == "application/vnd.oci.image.layer.v1.tar" for x in layers)
                and record["Layers"] == [blob(x, True) for x in layers]
                and config["rootfs"]["diff_ids"] == [x["digest"] for x in layers], "LAYER_MISMATCH")
        return manifest, entry["digest"]

def verify_loaded(image, manifest, digest):
    actual, = json.loads(docker("image", "inspect", image["reference"]))
    require((actual["Os"], actual["Architecture"]) == ("linux", "amd64") and not actual.get("Variant"),
            "LOADED_PLATFORM")
    require(actual["Id"] == image["image_id"] and image["reference"] in actual["RepoTags"], "LOADED_ID")
    # Слои в этом выпуске несжатые. Восстанавливаем OCI-манифест по ID и DiffID из Engine.
    manifest["config"]["digest"] = actual["Id"]
    for desc, diff in zip(manifest["layers"], actual["RootFS"]["Layers"], strict=True):
        desc["digest"] = diff
    require(sha(json.dumps(manifest, separators=(",", ":")).encode()) == digest, "LOADED_OCI_DIGEST")
    print("OK", image["reference"], actual["Id"], "OCI", digest, flush=True)

def load_all(root, images):
    require(len(images) == 4 and {im["service"] for im in images} == SERVICES.keys(), "IMAGE_SET")
    options = mode()
    existing = dict(line.split() for line in docker("image", "ls", "--no-trunc", "--format",
                    "{{.Repository}}:{{.Tag}} {{.ID}}").splitlines())
    with ExitStack() as stack:
        ready = []
        for image in images:
            name = SERVICES[image["service"]]
            ref = f"act-processor-{name}:{VERSION}"
            require(image["reference"] == ref and image["archive"] == f"images/{name}.tar", "WRONG_IMAGE")
            require(existing.get(ref, image["image_id"]) == image["image_id"], "TAG_CONFLICT")
            if name != "postgres":
                build = json.loads((root / "build" / (name + ".json")).read_bytes())
                require(build["containerimage.digest"] == image["digest"] == image["image_id"], "BUILD_DIGEST")
            else:
                require(image["digest"] == "sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42",
                        "POSTGRES_SOURCE")
            stream = stack.enter_context(tempfile.TemporaryFile(dir=root))
            with (root / image["archive"]).open("rb") as src:
                shutil.copyfileobj(src, stream, 1024 * 1024)
            stream.seek(0)
            require(hashlib.file_digest(stream, "sha256").hexdigest() == image["sha256"], "IMAGE_SHA256")
            stream.seek(0)
            ready.append((image, stream, *validate(stream, image)))
        print("ALL_IMAGES_CHECKED", "PLATFORM_FLAG" if options else "SINGLE_AMD64", flush=True)
        for image, stream, manifest, digest in ready:
            stream.seek(0)
            docker("load", *options, stream=stream)
            verify_loaded(image, manifest, digest)

def main(root, rev):
    sys.path.insert(0, str(Path("scripts").resolve()))
    import verify_release as v
    require(v.sha256_file(root / "SHA256SUMS") == SUMS, "SUMS_MISMATCH")
    require(v.verify_sha256sums(root) == 19, "CHECKSUM_COUNT")
    m = json.loads((root / "manifest.json").read_bytes())
    source = m["source"]
    require(m["version"] == Path("VERSION").read_text().strip() == VERSION and m["platform"] == "linux/amd64"
            and source["commit_sha"] == rev and source["worktree_dirty"] is False, "MANIFEST_MISMATCH")
    archive = root / source["archive"]
    require(v.sha256_file(archive) == source["sha256"], "SOURCE_SHA256")
    v.assert_safe_source_archive(archive)
    v.verify_reports(root, m)
    load_all(root, m["images"])
    print("OFFLINE RELEASE VERIFIED")

if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
PY
# BEGIN_HTTP_CONFIG
  set -C
  umask 022
  test "$(grep -c 'listen 8080;' docker/nginx/nginx.conf)" = 1
  sed '$i\    include /etc/nginx/act-http/api.conf;' docker/nginx/nginx.conf > nginx-first.conf
  cat > http-api.conf <<'HTTP_NGINX'
# Только интеграционные методы. Не передаём cookies или произвольные пути в приложение.
map "$request_method:$uri" $act_http_route {
    default 0;
    "GET:/health" 1;
    "GET:/v2/docs" 1;
    "GET:/v2/docs/rapidoc-15.0.0.min.js" 1;
    "GET:/v2/openapi.json" 1;
    "POST:/process-act" 1;
    "POST:/v2/process-act" 1;
    "~^GET:/v2/process-act/[A-Za-z0-9._-]{1,100}$" 1;
}

server {
    listen 18080;
    server_name _;
    access_log off;
    if ($act_http_route = 0) { return 404; }

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy no-referrer always;
    add_header Cache-Control no-store always;

    client_max_body_size 25M;
    proxy_connect_timeout 60s;
    proxy_send_timeout 900s;
    proxy_read_timeout 900s;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Cookie "";
    proxy_hide_header Set-Cookie;

    location /v2/process-act {
        client_max_body_size 105M;
        limit_req zone=api_limit burst=20 nodelay;
        error_page 413 = @v2_request_too_large;
        proxy_pass http://api_upstream$uri$is_args$args;
    }

    location @v2_request_too_large {
        default_type application/json;
        return 413 '{"contract_version":"2.0","request_id":null,"job_status":null,"verification_status":null,"result":null,"error":{"code":"REQUEST_TOO_LARGE","message":"Суммарный размер запроса превышает допустимый","retryable":false,"page_number":null,"side":null}}';
    }

    location = /process-act {
        limit_req zone=api_limit burst=20 nodelay;
        proxy_pass http://api_upstream$uri$is_args$args;
    }

    location / {
        proxy_pass http://api_upstream$uri$is_args$args;
    }
}
HTTP_NGINX
  cat > docker-compose.http.yml <<'HTTP_COMPOSE'
# Совместимость с v2026.12.29.2. В новом базовом Compose порт уже включён.
services:
  api:
    environment:
      REQUIRE_API_KEY: "true"
      API_KEY: ${API_KEY:?HTTP API requires a Bearer key}
  nginx:
    ports:
      - "${HTTP_API_BIND_IP:-127.0.0.1}:${HTTP_API_PORT:-18080}:18080"
    volumes:
      - ./nginx-first.conf:/etc/nginx/nginx.conf:ro
      - ./http-api.conf:/etc/nginx/act-http/api.conf:ro
HTTP_COMPOSE
# END_HTTP_CONFIG
  echo VERIFIED > .verified
)
```

Продолжайте только после `MANIFEST_OK`, `ALL_IMAGES_CHECKED` с режимом шага 1, четырёх строк `OK act-processor-...` с Image ID и дайджестом OCI, `OFFLINE RELEASE VERIFIED` и успешного окончания блока. На Docker 26.1.5 команда получает только заранее проверенные одноплатформенные данные через стандартный ввод. Для API ≥1.48 сохраняется `--platform linux/amd64`. При ошибке загрузки автоматического перехода в другой режим нет.

При несовпадении суммы, платформы, тега или идентификатора остановитесь. До `ALL_IMAGES_CHECKED` импорта не происходит. При обрыве позднее часть образов может уже находиться в Docker. Не запускайте Compose без отметки `.verified`, не очищайте Docker и не повторяйте создание каталога поверх существующей установки. Зафиксируйте последний успешный статус. При частичном импорте остановитесь до разбора. Не создавайте отметку вручную.

Дальше используется отдельный проект `act-first`. Убедитесь, что проекта и его томов ещё нет. Команды рассчитаны на выделенную ВМ с обычным Docker без переназначения UID. Значения секретов генерируются на ВМ, не выводятся. Храните их только внутри контура по правилам управления секретами.

```bash
set +x
cd /srv/act-first
docker_first() {
  local cmd=(docker --host unix:///var/run/docker.sock)
  if [[ ! -w /var/run/docker.sock ]]; then cmd=(sudo -- "${cmd[@]}"); fi
  env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "${cmd[@]}" "$@"
}
compose_first() {
  docker_first compose -p act-first --env-file .env \
    -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.http.yml "$@"
}
(
  set -euo pipefail
  test "$PWD" = /srv/act-first
  test -f .verified
  existing=$(docker_first ps -aq --filter label=com.docker.compose.project=act-first)
  volumes=$(docker_first volume ls -q --filter label=com.docker.compose.project=act-first)
  test -z "$existing$volumes"
  umask 077
  v=$(cat VERSION)
  gid=$(docker_first run --rm --pull never --network none --entrypoint id "act-processor-nginx:$v" -g)
  sudo install -d -m 0750 -g "$gid" docker/nginx/certs
  if sudo test ! -e /srv/act-pki/server.crt && sudo test ! -e /srv/act-pki/server.key; then
    echo OCR_TLS_PENDING
  else
    sudo test -s /srv/act-pki/server.crt
    sudo test -s /srv/act-pki/server.key
    for file in server.crt server.key; do
      sudo install -m 0640 -g "$gid" "/srv/act-pki/$file" "docker/nginx/certs/$file"
    done
  fi
  sudo bash scripts/prepare_dirs.sh
  set -C
  {
    python3 scripts/generate_secrets.py
    printf 'VERSION=%s\n' "$v"
    echo 'CORS_ORIGINS=https://ocr.delta.local'
    echo 'HTTP_API_BIND_IP=10.77.95.68'
    echo 'HTTP_API_PORT=18080'
    echo 'TLS_SERVER_NAME=ocr.delta.local'
    echo 'LLM_GATEWAY_BASE_URL=https://llmgate.delta.local:8443'
    echo 'LLM_GATEWAY_MODEL=qwen3.8'
    echo 'OCR_MAX_INFLIGHT=1'
    echo 'API_V2_WORKER_CONCURRENCY=1'
  } > .env
  compose_first config --quiet
  compose_first up -d --no-build --pull never --wait --wait-timeout 240
  compose_first ps --format 'table {{.Service}}\t{{.Health}}\t{{.Ports}}'
)
```

Ожидаются `healthy` у db, api, frontend, nginx. Публикация портов хоста разрешена только у nginx. Проверьте в выводе `10.77.95.68:18080->18080/tcp` и публикацию 80 и 443. До шага 5 ключ шлюза отсутствует. Просмотр документации работает, вызовы распознавания пока не выполняйте. При новом SSH-входе повторите только `cd` и определения `docker_first` и `compose_first` из начала блока.

## 4. Проверка документации и первый отчёт

### 4.А. HTTP работает до получения сертификата OCR

**Windows VDI, Git Bash**. Проверьте доступ из доверенной сети. Блок не использует ключи и не выводит содержимое ответов.

```bash
(
  set -euo pipefail
  base=http://10.77.95.68:18080
  for p in /health /v2/docs /v2/docs/rapidoc-15.0.0.min.js /v2/openapi.json /v2/process-act/TEST-AUTH / /api/auth/login /docs; do
    case "$p" in
      /v2/process-act/TEST-AUTH) expected=401 ;;
      /|/api/auth/login|/docs) expected=404 ;;
      *) expected=200 ;;
    esac
    code=$(curl -q -s --connect-timeout 8 --max-time 30 -o /dev/null -w '%{http_code}' "$base$p") \
      || { echo "$p CURL_EXIT=$?"; exit 1; }
    echo "$p $code"
    test "$code" = "$expected"
  done
  echo HTTP_API_OK
)
```

Ожидаются четыре ответа 200, один 401 и три 404. Откройте **`http://10.77.95.68:18080/v2/docs`** по IP. Проверьте POST, GET и схемы. JSON доступен на `http://10.77.95.68:18080/v2/openapi.json`. Не вводите ключи в RapiDoc. Для рабочих вызовов v1/v2 нужен тестовый Bearer, его использует шаг 6. С разрешённой для отрицательного теста машины вне доверенного сегмента выполните `curl -q -s --connect-timeout 5 --max-time 8 -o /dev/null -w '%{http_code}' http://10.77.95.68:18080/health`. Ожидается отказ соединения или таймаут без HTTP-ответа. Любой HTTP-ответ означает, что требуется закрыть маршрут. Если проверка недоступна, укажите `ACL_UNKNOWN`.

**Linux ВМ**. Проверьте через HTTP nginx схему, состояние БД и отказ без ключа.

```bash
python3 - <<'PY'
import json, urllib.request, urllib.error
def fetch(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://10.77.95.68:18080" + path, timeout=15) as r:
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

### 4.Б. Приёмка HTTPS после выдачи сертификата OCR

При `OCR_TLS_PENDING` запишите этот статус и перейдите к шагу 5 при готовности шлюза. До выдачи сертификата OCR приёмка HTTPS остаётся открытой. Когда на ВМ в `/srv/act-pki` установлена и проверена пара сертификата и ключа, для первого перехода с временного сертификата выполните в сессии шага 3 следующий блок. Для замены уже действующей пары требуется отдельная процедура ротации.

```bash
(
  set -euo pipefail
  cd /srv/act-first
  gid=$(docker_first run --rm --pull never --network none --entrypoint id "act-processor-nginx:$(cat VERSION)" -g)
  for f in server.crt server.key; do
    sudo test ! -e "docker/nginx/certs/$f"
    sudo test -s "/srv/act-pki/$f"
  done
  for f in server.crt server.key; do
    sudo install -m 0640 -g "$gid" "/srv/act-pki/$f" "docker/nginx/certs/$f"
  done
  compose_first run --rm --no-deps --pull never nginx nginx -t
  compose_first up -d --no-deps --no-build --pull never --force-recreate --wait nginx
)
```

Если пара была установлена на шаге 3, сразу выполните проверки ниже. После пересоздания nginx повторите 4.А.

**Windows VDI, первое окно Git Bash**. Корпоративный УЦ должен быть доверенным для curl и браузера. Блок закрепляет IP только для этих запросов и проверяет TLS по имени. Он рассчитан на разрешённый прямой маршрут к ВМ. Если прокси скрывает адрес назначения, проверка адреса не пройдёт. Не обходите настройки прокси.

```bash
(
  set -euo pipefail
  for p in /health /v2/docs /v2/docs/rapidoc-15.0.0.min.js /v2/openapi.json; do
    case "$p" in
      /v2/docs) expected=text/html ;;
      *.js) expected=text/javascript ;;
      *) expected=application/json ;;
    esac
    info=$(curl -q -s --resolve ocr.delta.local:443:10.77.95.68 \
      --connect-timeout 8 --max-time 30 -o /dev/null \
      -w '%{remote_ip} %{http_code} %{size_download} %{content_type}' "https://ocr.delta.local$p") \
      || { echo "$p CURL_EXIT=$?"; exit 1; }
    read -r peer http size mime <<<"$info"
    if [[ $peer != 10.77.95.68 || $http != 200 || ! $size =~ ^[1-9][0-9]*$ || ${mime%%;*} != "$expected" ]]; then
      echo "$p HTTPS_CHECK_FAILED"
      exit 1
    fi
    echo "$p $http $expected $size"
  done
)
```

Ожидаются четыре HTTP 200 и ненулевые размеры. По порядку типы должны быть JSON, HTML, JavaScript, JSON. При ошибке остановитесь. Не отключайте проверку TLS и не правьте hosts.

В браузере VDI при подтверждённом разрешении имени откройте `https://ocr.delta.local/v2/docs`. Если имя не подтверждено, откройте **`https://10.77.95.68/v2/docs`**. Браузер должен доверять цепочке и подтвердить IP по SAN. При предупреждении сертификата остановитесь. Настройка curl на браузер не распространяется. Проверьте отображение схем и описаний POST и GET, загрузку JS с того же узла без CDN. Не вводите ключи в RapiDoc и не нажимайте TRY. Зафиксируйте результат документации отдельно от проверки модели.

## 5. Подключение LiteLLM (4.013)

Приступайте после проверки документации на шаге 4.А. В первом окне Git Bash на VDI выполните 5.А. Второе окно с SSH-сеансом шага 3 оставьте открытым для 5.Б. Сертификат HTTPS для входящих запросов OCR и результат подбора шаблонов в 0.8 не влияют на доверие к шлюзу.

### 5.А. Windows VDI → ВМ · установка открытого корня LiteLLM

В первом окне Git Bash на VDI повторите блок 0.5. Если доверенный файл уже подготовлен, его происхождение подтверждено и получены `FILE=HTTP_401` и `SSH_EXIT=0`, переходите к 5.Б. Если файла нет, проверьте корень по 0.6 и выполните блок ниже. При ошибке проверки существующего файла остановитесь и проверьте его происхождение и доступность.

**Этот блок изменяет ВМ.** Выполняйте только с правом записи через sudo и после успешного 0.6 (`ROOT=UNIQUE`, `CORP_CA=HTTP_401`, `SSH_EXIT=0`). Если срок ключа истёк, повторите блок Б подготовки SSH. Вставьте блок целиком в Git Bash на VDI. Введите пароль Linux только в штатном запросе sudo. Не включайте трассировку. При отсутствии полномочий остановитесь перед этим блоком.

Из `LocalMachine\Root` по SSH передаётся только открытый сертификат. Блок сверяет SHA-256 исходного DER на VDI и ВМ, проверяет имя и цепочку шлюза без ключа, затем создаёт при необходимости каталог `/srv/act-pki` и файл `ca.pem`. Системное доверие, серверный ключ и сертификат OCR не меняются. Ни установка пакетов, ни перезапуск сервисов не выполняются.

```bash
(
  set +x +e +u +a
  trap - ERR
  echo BEGIN_GATEWAY_CA_INSTALL
  trap 'echo END_GATEWAY_CA_INSTALL' EXIT
  [[ $(timeout --version 2>/dev/null) == *coreutils* ]] || { echo ROOT=NO_TIMER; exit 1; }
  data=$(MSYS2_ARG_CONV_EXCL='*' timeout -k 3 25 powershell.exe -NoProfile -NonInteractive -Command "$(cat <<'PS'
$ErrorActionPreference = 'Stop'
$now = Get-Date
$roots = @(Get-ChildItem -LiteralPath 'Cert:\LocalMachine\Root' | Where-Object {
  $_.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -eq 'delta-AUS-CA' -and
  $_.NotBefore -le $now -and $now -lt $_.NotAfter -and
  $_.Subject -eq $_.Issuer -and
  $_.Extensions['2.5.29.19'].CertificateAuthority
})
if ($roots.Count -eq 1) {
  $der = $roots[0].RawData
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try { $hex = [BitConverter]::ToString($sha.ComputeHash($der)).Replace('-', '') }
  finally { $sha.Dispose() }
  $hex + ':' + [Convert]::ToBase64String($der)
} elseif ($roots.Count -eq 0) { 'NO_MATCH' }
else { 'AMBIGUOUS' }
PS
)" </dev/null 2>/dev/null) || { echo ROOT=UNAVAILABLE; exit 1; }
  data=${data%$'\r'}
  if [[ $data == NO_MATCH || $data == AMBIGUOUS ]]; then echo "ROOT=$data"; exit 1; fi
  [[ ${#data} -le 32833 && $data =~ ^([A-F0-9]{64}):(MI[A-Za-z0-9+/]+=*)$ ]] || { echo ROOT=INVALID; exit 1; }
  digest=${BASH_REMATCH[1]}
  public_ca=${BASH_REMATCH[2]}
  unset data
  echo ROOT=UNIQUE
  host=("${ocr_ssh[@]}" -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no
        -o ForwardAgent=no -o ClearAllForwardings=yes -o Hostname=10.77.95.68
        -o HostKeyAlias=ocr.delta.local -o ConnectTimeout=8 -o ServerAliveInterval=5
        -o ServerAliveCountMax=2 -p 22 ocr.delta.local)
  check=$(cat <<'PY'
import base64, hashlib, http.client, os, pathlib, ssl, sys, tempfile

def verify():
    dest = pathlib.Path("/srv/act-pki/ca.pem")
    before = sys.argv[2] == "before"
    if before:
        der = base64.b64decode(sys.stdin.buffer.read(32769).strip(), validate=True)
    else:
        der = ssl.PEM_cert_to_DER_cert(dest.read_text("ascii"))
    if hashlib.sha256(der).hexdigest().upper() != sys.argv[1]:
        sys.exit("SHA256=MISMATCH")
    if before:
        ctx = ssl.create_default_context(cadata=der)
    else:
        ctx = ssl.create_default_context(cafile=str(dest))
    ctx.hostname_checks_common_name = False
    conn = http.client.HTTPSConnection("llmgate.delta.local", 8443, context=ctx, timeout=7)
    try:
        conn.request("GET", "/v1/models")
        code = conn.getresponse().status
    finally:
        conn.close()
    if code != 401:
        sys.exit("GATEWAY=CHECK")
    if before:
        if dest.parent.exists() and not os.access(dest.parent, os.X_OK):
            sys.exit("DIRECTORY=CHECK")
        with tempfile.NamedTemporaryFile(dir="/tmp", prefix="act-ca-", delete=False) as f:
            f.write(der)
        print(f.name)
    else:
        print("SHA256=OK")
        print("FILE=HTTP_401")

try:
    verify()
except ssl.SSLCertVerificationError as exc:
    sys.exit("VERIFY_" + str(exc.verify_code))
except (OSError, ValueError, http.client.HTTPException):
    sys.exit("GATEWAY_OR_FILE=CHECK")
PY
)
  tmp=$(printf '%s\n' "$public_ca" | timeout -k 3 40 ssh -T "${host[@]}" \
    "timeout 25 python3 -IBS -c '$check' $digest before") || { echo BEFORE=FAILED; exit 1; }
  unset public_ca
  [[ $tmp =~ ^/tmp/act-ca-[a-z0-9_]{8}$ ]] || { echo BEFORE=UNKNOWN; exit 1; }
  echo BEFORE=OK
  put=$(cat <<'PY'
import hashlib, os, pathlib, ssl, stat, sys, tempfile

def safe(path, kind):
    s = path.lstat()
    if not kind(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:
        sys.exit("CA_FILE=UNSAFE")

def install():
    der = sys.stdin.buffer.read(32769)
    if len(der) > 32768 or hashlib.sha256(der).hexdigest().upper() != sys.argv[1]:
        sys.exit("SHA256=MISMATCH")
    pem = ssl.DER_cert_to_PEM_cert(der).encode("ascii")
    folder = pathlib.Path("/srv/act-pki")
    safe(folder.parent, stat.S_ISDIR)
    os.umask(0o022)
    folder.mkdir(mode=0o711, exist_ok=True)
    safe(folder, stat.S_ISDIR)
    dest = folder / "ca.pem"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        name = f.name
        try:
            f.write(pem)
            f.flush()
            os.fchmod(f.fileno(), 0o644)
            os.fsync(f.fileno())
            try:
                os.link(name, dest)
            except FileExistsError:
                safe(dest, stat.S_ISREG)
                if dest.stat().st_size != len(pem) or dest.read_bytes() != pem:
                    sys.exit("CA_FILE=CONFLICT")
                return "PRESENT"
            return "CREATED"
        finally:
            os.unlink(name)

try:
    print("CA_FILE=" + install())
except (OSError, ValueError):
    sys.exit("CA_FILE=CHECK")
PY
)
  ssh -tt "${host[@]}" "set -e
    exec 3< '$tmp'
    rm -- '$tmp'
    sudo /usr/bin/python3 -IBS -c '$put' $digest <&3" || {
      echo INSTALL=CHECK
      timeout 15 ssh -T "${host[@]}" "rm -f -- '$tmp'" </dev/null 2>/dev/null || echo TEMP=CLEANUP_UNKNOWN
      exit 1
    }
  timeout -k 3 40 ssh -T "${host[@]}" "timeout 25 python3 -IBS -c '$check' $digest after" </dev/null
  echo "SSH_EXIT=$?"
) || :
```

- Ожидаются `ROOT=UNIQUE`, `BEFORE=OK`, `CA_FILE=CREATED` или `CA_FILE=PRESENT`, затем `SHA256=OK`, `FILE=HTTP_401` и `SSH_EXIT=0`. Повторная проверка читает файл без sudo. После установки повторите 0.5 в том же окне. Для перехода к 5.Б нужны `FILE=HTTP_401` и `SSH_EXIT=0`. Занятый nginx порт 18080 ожидаем. При `FILE=HTTP_401` ошибка системного доверия сама по себе не мешает подключению с указанным файлом.
- `PRESENT` означает, что файл уже совпадает. `CONFLICT` означает другое содержимое. `UNSAFE` указывает на ссылку, неподходящего владельца, тип или права. Блок не заменяет существующий файл и не расширяет права существующего каталога. Для нового каталога задаются права 0711, для открытого сертификата 0644. Не меняйте права закрытого ключа OCR.
- При ошибке, несовпадении суммы, обрыве или отсутствии любой ожидаемой строки остановитесь до ввода ключа LiteLLM. Временная копия открытого DER в `/tmp` доступна только пользователю SSH и удаляется перед sudo. При обрыве она может остаться. После `CREATED` файл остаётся и при сбое повторной проверки. Повторите 0.6 и 5.А, не удаляйте существующие файлы и не отключайте проверку TLS. Сохраните только статусы внутри контура.

### 5.Б. Linux ВМ · подключение API к LiteLLM

Только после успешной проверки файла в 5.А вернитесь во второе окно с SSH-сеансом шага 3. Для 5.Б нужен действующий виртуальный ключ OCR из защищённого хранилища. Разрешена **только `qwen3.8`** без thinking и внешнего fallback. Требуется активная Qwen3.8-27B FP8 с поддержкой изображений. Мастер-ключ LiteLLM, ключ vLLM и входящий ключ Стройбата не подходят. `qwen3.8-ocr` зарезервирован для конечного варианта после обучения и приёмки LoRA.

Блок проверяет DNS, наличие файла УЦ шлюза, TLS на `llmgate.delta.local:8443`, отказ без ключа и список моделей с ключом из контейнера api. Прямой маршрут OCR → `llm.delta.local:8000` запрещён. Статус запрета берётся из действующей сетевой политики. Если подтверждение недоступно, зафиксируйте `GPU_POLICY_UNKNOWN`. Доступность шлюза сама по себе запрет не доказывает. Без разрешённого маршрута, доверенных УЦ или ключа оставьте сервис в режиме шага 4.

Выполните один раз в той же SSH-сессии. Если нужно вставить блок из буфера обмена, дождитесь запроса ключа перед его вводом. Будет короткое прерывание документации при пересоздании api и nginx. Ключ вводите только по скрытому запросу. Не вставляйте его в текст команды.

```bash
(
  set -euo pipefail
  cd /srv/act-first
  getent ahostsv4 llmgate.delta.local | awk '$1!="10.77.95.88" {bad=1} END {exit (!NR || bad)}'
  sudo test -s /srv/act-pki/ca.pem
  sudo install -m 0444 /srv/act-pki/ca.pem config/gateway-ca.pem
  code=$(timeout 20 python3 -IBS - <<'PY'
import http.client, ssl
ctx = ssl.create_default_context(cafile="config/gateway-ca.pem")
conn = http.client.HTTPSConnection("llmgate.delta.local", 8443, timeout=15, context=ctx)
conn.request("GET", "/v1/models")
print(conn.getresponse().status)
conn.close()
PY
  )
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
        raise SystemExit("KEY_FORMAT_ERROR")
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

Первый запрос без ключа должен вернуть `MODELS_NO_KEY 401`. При другом коде сохраните `MODELS_NO_KEY` с фактическим значением и остановитесь до ввода ключа. Контрольная точка с ключом — `MODELS_HTTP 200` и `MODEL_OK qwen3.8 TLS_OK`. Повторите шаг 4. Если ключ уже записан, не добавляйте его второй раз.

## 6. Linux ВМ · проверка API с двумя синтетическими страницами

Запускайте после шага 5. Команда из контейнера api обращается к HTTP nginx внутри сети Compose по имени сервиса, использует входящий ключ только внутри процесса и создаёт одно новое тестовое задание. Ключ модели использует сам процессор. Время начала и окончания в UTC нужно для сопоставления с учётом шлюза. Тела запросов и ответов в отчёт не входят.

```bash
compose_first exec -T api python - <<'PY'
import io, json, os, time, uuid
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
with httpx.Client(base_url="http://nginx:18080", timeout=30, trust_env=False) as c:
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
            print("END", datetime.now(timezone.utc).isoformat())
            break
        check(state in ("QUEUED","PROCESSING"), "JOB_FAILED")
        time.sleep(5)
    else:
        raise SystemExit("POLL_TIMEOUT")
PY
```

Успех обработки — `POST_HTTP 202`, затем `GET_HTTP 200 COMPLETED PROCESSED=2` и подтверждение от шлюза. На тестовых страницах допустимы REJECTED и PENDING_REVIEW. Это проверка маршрута и завершения обработки, точность OCR по ней не оценивается. При таймауте сохраните тестовый идентификатор и не создавайте дубликат.

### Проверка со стороны платформы

Только при имеющемся административном доступе с **VDI**, сразу после теста выполните блок в Git Bash. Он считает успешные вызовы от IP OCR за последние 15 минут на nginx шлюза и проверяет версию vLLM и ревизию модели на целевой ноде. Журналы остаются на шлюзе. Соединения с GPU из OCR нет.

```bash
(
  opts=(-T -o ClearAllForwardings=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no
        -o ForwardAgent=no -o ConnectTimeout=8)
  ssh "${opts[@]}" llmgate.delta.local 'bash -seuo pipefail' <<'GATE' || echo GATEWAY_UNKNOWN
nginx=$(docker ps -q --filter label=com.docker.compose.project=llm-gateway --filter label=com.docker.compose.service=nginx)
[[ $nginx =~ ^[0-9a-f]+$ ]]
docker logs --since 15m "$nginx" 2>/dev/null |
  awk '$1=="10.77.95.68" && $6=="\"POST" && $7=="/v1/chat/completions" && $9==200 {n++}
       END {print "OCR_CHAT_HTTP_200_15M", n+0}'
GATE
  ssh "${opts[@]}" llm.delta.local 'bash -seuo pipefail' <<'GPU' || echo VLLM_UNKNOWN
node=$(docker ps -q --filter label=com.docker.compose.project=llm-gpu-node --filter label=com.docker.compose.service=vllm-qwen)
[[ $node =~ ^[0-9a-f]+$ ]]
docker exec -i "$node" python3 -B - <<'PY'
from importlib.metadata import version
from pathlib import Path
import re
print("VLLM", version("vllm"))
args = Path("/proc/1/cmdline").read_bytes().split(b"\0")
revs = [a.rsplit(b"/", 1)[-1] for a in args if re.fullmatch(rb"/models/revisions/[^/]+/[^/]+/[0-9a-f]{40}", a)]
print("QWEN_REVISION", revs[0].decode() if len(revs) == 1 else "UNKNOWN")
PY
GPU
)
```

Счётчик nginx не различает ключи и параллельные задания. При NAT, другом формате журнала или отсутствии данных он может быть нулевым. Сопоставьте интервал `START`–`END` с доступной статистикой LiteLLM по ключу OCR, модели и внутреннему маршруту. Если нет доступа к статистике, сведениям о маршруте, сетевой политике или версии, отметьте соответствующие поля `UNKNOWN`. Приёмка процессора остаётся открытой до проверки этих данных.

## Откат дополнительного порта в выпуске v2026.12.29.2

Только при необходимости отката сначала закройте удалённый доступ к 18080 сетевым правилом. В сессии шага 3 на ВМ пересоздайте только nginx с исходной конфигурацией. До приёмки корпоративного сертификата документация при таком откате может стать недоступной.

```bash
(
  set -euo pipefail
  cd /srv/act-first
  docker_first compose -p act-first --env-file .env \
    -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml \
    up -d --no-deps --no-build --pull never --force-recreate --wait nginx
)
```

Убедитесь, что 18080 больше не отвечает с VDI, а 80 и 443 сохранены. Повторите проверку HTTPS из 4.Б при наличии доверенной пары. После отката не выполняйте `compose_first up` до возврата HTTP. Для возврата выполните `compose_first up -d --no-deps --no-build --pull never --force-recreate --wait nginx` и повторите шаг 4. Данные и тома сохраняются.

## Результаты шагов 1–6

Результаты всех этапов остаются внутри контура. Для внутреннего протокола сохраните следующие данные. Если шаг не состоялся, укажите причину вместо OK.

```text
1. Документация — дата, время с часовым поясом, оператор
Git / Linux / Python / Docker / Compose, CPU, RAM, свободное место, DNS ВМ, NTP, порты
BROWSER_RELEASE_OK или RELEASE_TAG_OK / VM_OCR_DNS_OK / LOAD_MODE / PILOT_PROFILE_OK / PREFLIGHT_OK
TRANSFER_OK с тегом, SHA-1, SHA-256 / MANIFEST_OK
ALL_IMAGES_CHECKED и 4 строки OK act-processor-… с Image ID и дайджестом OCI / OFFLINE RELEASE VERIFIED
Сервис, Health, Ports для четырёх контейнеров
HTTP_API_OK, DOCS_OK, проверка ограничений по источникам
OCR_TLS_PENDING либо 4 ответа через --resolve и HTTPS в браузере без предупреждений
RapiDoc в браузере, POST и GET видны, CDN не требуется — да/нет

2. Процессор — дата, время с часовым поясом, оператор, тот же тег и SHA-1
Статус правила запрета прямого доступа к GPU, версия vLLM, ревизия Qwen3.8
5.А — статус установки или ранее проверенный файл, FILE=HTTP_401, SSH_EXIT=0
5.Б — MODELS_NO_KEY / MODELS_HTTP / MODEL_OK / повтор шага 4
START с тестовым ID / AUTH_OK / POST_HTTP / GET_HTTP со статусами и длительностью
OCR_CHAT_HTTP_200_15M / LiteLLM — число успешных вызовов OCR на qwen3.8 за интервал, внутренний маршрут подтверждён да/нет

Сбой — номер шага, VDI или ВМ, время, код выхода, HTTP-код или краткий тип ошибки
```

При ошибке сразу выполните `echo "$?"` в той же оболочке. Для диагностики контейнеров используйте на ВМ `compose_first ps --format 'table {{.Service}}\t{{.Health}}\t{{.Ports}}'`. При несовпадении хешей, ошибке TLS, 401/403 с ключом, 429 или 5xx остановите текущий шаг и запишите только тип ошибки и код. Не отправляйте скриншоты, полные журналы, `docker inspect`, раскрытый Compose, переменные окружения, ключи, пароли, PEM, фото, запросы или ответы API. Не размещайте подробные отчёты шагов 1–6 на GitHub.

Для согласованной остановки этого стенда выполните на ВМ `compose_first stop`. Для возврата той же конфигурации после освобождения портов выполните `compose_first up -d --no-build --pull never --wait --wait-timeout 240` и повторите шаг 4. Не удаляйте тома и не запускайте повторно первичную установку поверх существующих данных.
