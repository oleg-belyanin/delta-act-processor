# 4.010 · Первый запуск через GitHub и Windows VDI

Документная проверка от 29.12.2026, исполнитель Codex. Начало 2026-12-29T12:33:15+03:00, завершение 2026-12-29T12:43:31+03:00, активное время 10m. Закрывает только 4.010. Оценка до реализации укладывалась в 250 тысяч токенов. Публикация, проверка документации и реальный инференс имеют собственные карточки 4.011–4.013.

## Срез и review

- Ubuntu 22.04.5 x86_64, Bash 5.1.16, Python 3.12.7 из .venv, Docker Compose 5.3.1. Ветка main, HEAD `b73403df48518c0e8c81499ea2107969985b4919`, формат Git SHA-1. Рабочее дерево до правок содержало изменённые и неотслеживаемые файлы, включая реализацию v2, выпуск и документацию. Этот SHA сам по себе не идентифицирует готовый выпуск.
- Прочитан локальный LLMServer, HEAD `8f1fb6df2f9381a7c5be15d08592e4f7e42220b0cd3c38ddabe614f6081b3676` в формате SHA-256, с локальными правками в docs/ARCHITECTURE.md и gateway/config/nginx.conf. Сопоставлены gateway/scripts/render-litellm-config.sh, gateway/config/litellm.base.yaml, nginx и gpu-node/docker-compose.yml. Для GPU_NODES определены две базовые группы, OCR использует qwen3.8 без thinking. Подключение qwen3.8-ocr требует отдельной LoRA и маршрута.
- [Архитектура](../architecture.md), [план](../implementation-plan.md) и [инструкция](../admin-first-start.md) сверены с build_release.py, verify_release.py, Compose, правами nginx, роутером v2 и ocr_service.py. Выбран отдельный первичный проект с явной моделью, корпоративным TLS и готовыми образами. Установщик штатного контура требует пустой каталог. Смешивать его состояние и тома первого стенда нельзя.
- Окно GitHub и формат SHA-1 сообщены владельцем. Фактический доступ VDI к тегу и вложениям, доверие CA, выдача ключа, версии образов, размещение и доступность модели на стенде пока не проверялись.

## Результаты

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git rev-parse --show-object-format HEAD`, `git status --short --branch` | 0 | Срез указан выше |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` | 0 | 13 проверок процесса и ссылок |
| `timeout 60 .venv/bin/python -m pytest -q docker/api/tests/test_stroybat_v2.py docker/api/tests/test_ocr_gateway.py --disable-warnings --tb=short` | 0 | 165 passed, 2 warnings |
| `git diff --check` | 0 | Предупреждение Git о CRLF в ранее изменённом router_acts.py |
| Проверка блоков, локальных ссылок и выбора коммита тега | 0 | 8 блоков Bash, 5 фрагментов Python, простой и аннотированный тег, несовпадение имени |
| Два разбора Compose с синтетическим окружением | 0 | Четыре сервиса, pull_policy never, авторизация включена, qwen3.8 с ключом и до его выдачи |
| Запрос из шага 6 через FastAPI TestClient | 0 | 401, 400, POST 202, GET 200, COMPLETED, две PROCESSED, PENDING_REVIEW |

Первичная попытка TestClient в песочнице прервана (130), диагностическая проверка OpenAPI остановлена по timeout (124). Профильный pytest и синтетический запрос повторены вне песочницы. В проверке запроса HTTP перенаправлен в локальный ASGI-клиент, TLS, БД и распознавание заменены фикстурами, обработчик задания вызван перед опросом. Этот результат не подтверждает TLS, работу фонового воркера, контейнеров, Windows VDI или генерацию Qwen3.8.

## Команды дополнительных локальных проверок

```bash
PYTHONPATH=docker/api/tests .venv/bin/python - <<'PY'
from pathlib import Path
import subprocess,re,os
from test_plan_process import link_targets,heading_anchors
doc=Path("docs/admin-first-start.md").read_text()
shell=re.findall(r"```bash\n(.*?)\n```",doc,re.S)
blocks=re.findall(r"<<'PY'\n(.*?)\nPY\n",doc,re.S)
for cmd in shell:
    subprocess.run(["bash","-n"],input=cmd,text=True,check=True)
for code in blocks: compile(code,"instruction","exec")
assert "](" not in doc
print(len(shell),"bash",len(blocks),"python")
for file in "README.md INSTALLATION.md docs/INDEX.md docs/technical_manual.md docs/infrastructure_request.md docs/release.md docs/architecture.md docs/stroybat_component_interaction.md docs/implementation-plan.md docs/admin-first-start.md docs/evidence/github-first-start-2026-12-29.md".split():
    path=Path(file)
    assert path.exists(),path
    for target in link_targets(path):
        dest,_,anchor=target.partition("#")
        from urllib.parse import unquote
        f=path.parent/unquote(dest)
        if not f.exists() or anchor and f.suffix==".md" and anchor not in heading_anchors(f):
            raise AssertionError((file,target))
    assert not any(line.rstrip()!=line for line in path.read_text().splitlines()),file
print("links checked")
tag="v2026.12.29.1"
cmd=next(line for line in shell[1].splitlines() if "commit=$(awk" in line)
for case in ["lightweight","annotated","wrong"]:
    refs="a"*40+"\trefs/tags/"+tag
    if case=="annotated": refs="b"*40+"\trefs/tags/"+tag+"\n"+refs+"^{}"
    if case=="wrong": refs=refs.replace(tag,"other")
    r=subprocess.run(["bash","-c",cmd+'\ntest "$commit" = "$rev"'],env=dict(os.environ,v=tag,refs=refs,rev="a"*40))
    assert r.returncode==int(case=="wrong")
print("tag cases OK")
PY
set -eo pipefail
docker compose version
for model in off on; do
  key=''
  if [ "$model" = on ]; then key=synthetic-test; fi
  env -i HOME="$HOME" PATH="$PATH" VERSION=v2026.12.29.1 API_KEY=test-api ADMIN_PASSWORD=synthetic-test JWT_SECRET_KEY=synthetic-test POSTGRES_PASSWORD=synthetic-test LLM_GATEWAY_MODEL=qwen3.8 LLM_GATEWAY_API_KEY="$key" LLM_GATEWAY_BASE_URL=https://llmgate.delta.local:8443 docker compose -p act-first --env-file /dev/null -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml config --format json | .venv/bin/python -c 'import json,sys
s=json.load(sys.stdin)["services"]
assert set(s)=={"db","api","frontend","nginx"}
assert all(v["pull_policy"]=="never" for v in s.values())
a=s["api"]["environment"]
assert a["LLM_GATEWAY_MODEL"]=="qwen3.8" and a["LLM_GATEWAY_BASE_URL"]=="https://llmgate.delta.local:8443"
assert bool(a["LLM_GATEWAY_API_KEY"])==(sys.argv[1]=="on")
assert a["REQUIRE_API_KEY"]=="true"
print("OK",sys.argv[1])' "$model"
done
PYTHONPATH=docker/api:docker/api/tests timeout 35 .venv/bin/python - <<'PY'
import os, re, subprocess, tempfile, asyncio, ssl
from pathlib import Path
from unittest.mock import patch
import pytest,httpx
from test_stroybat_v2 import v2_env
doc=Path("docs/admin-first-start.md").read_text()
shell=re.findall(r"```bash\n(.*?)\n```",doc,re.S)
blocks=re.findall(r"<<'PY'\n(.*?)\nPY\n",doc,re.S)
for cmd in shell:
    subprocess.run(["bash","-n"],input=cmd,text=True,check=True)
for code in blocks: compile(code,"instruction","exec")
assert "](" not in doc
print(len(shell),"bash",len(blocks),"python")
with tempfile.TemporaryDirectory(dir=".") as d, pytest.MonkeyPatch.context() as mp:
    state,c,_,service=v2_env.__wrapped__(mp,Path(d))
    import router_stroybat
    mp.setattr(router_stroybat,"REQUIRE_API_KEY",True)
    mp.setattr(router_stroybat,"API_KEY","synthetic")
    mp.setenv("API_KEY","synthetic")
    mp.setenv("LLM_GATEWAY_CA_CERT","synthetic")
    class Session:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,*args,**kwargs): return c.post(*args,**kwargs)
        def get(self,url,**kwargs):
            asyncio.run(service.process_job(url.split("/")[-1]))
            return c.get(url,**kwargs)
    with patch.object(httpx,"Client",return_value=Session()),patch.object(ssl,"create_default_context",return_value=None):
        exec(blocks[-1],{})
    assert len(state["calls"])==2
PY
```
