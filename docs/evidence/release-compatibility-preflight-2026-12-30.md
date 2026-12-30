# 4.017 · Первичная проверка совместимости выпуска

30.12.2026, Codex. Предварительный локальный прогон. Карточка начата в 04:09:00 МСК, оценка до начала работы менее 250 тысяч токенов. Исходная main `edf86af0ea83555a714016667caa045c4307799a`, публичная main `0183f53f5239df6de35bb89703fb1cd4247a46a2`. При старте дерево чистое. Прогон выполнен с правками плана и протоколов. Файлы выпуска и сценарии не менялись.

## Ограничение загрузчика

В шаге 3 [инструкции](../admin-first-start.md) используется [verify_release.py](../../scripts/verify_release.py) из архива. Режим `--load-only` вызывает загрузку каждого образа с явным выбором `linux/amd64`, затем проверяет Image ID, ОС и архитектуру. Для трёх собранных образов дополнительно сверяется значение из метаданных Buildx. Для PostgreSQL digest относится к исходному образу из реестра. Вывод digest из манифеста сам по себе не подтверждает происхождение загруженного образа.

Для [docker image load с --platform](https://docs.docker.com/reference/cli/docker/image/load/) нужны поддержка флага в клиенте и согласованный API от 1.48. По [таблице Docker Engine](https://docs.docker.com/reference/api/engine/) верхняя граница API у ветки 26.1 равна 1.45, поддержка 1.48 появилась в 28.0. Базовое требование VM-03 к версии движка недостаточно для этого сценария. Подмена номера API или удаление флага из команды на ВМ не допускается.

## Воспроизведение без загрузки в Docker

Из корня репозитория при наличии локальной копии опубликованного архива в `dist`. Проверка читает только проверенный по SHA-256 выпуск. Временная распаковка выполняется внутри `dist`. Системные службы не вызываются.

```bash
set -eu
for py in .venv/bin/python /usr/bin/python3.13; do
  "$py" -IBS - <<'PY'
import hashlib, inspect, json, pathlib, sys, tarfile, tempfile
from unittest.mock import patch
P = pathlib.Path
sys.path.insert(0, str(P("scripts").resolve()))
import verify_release as current
import release_lib as lib

version = "v2026.12.29.2"
bundle = P("dist/act-processor-" + version + ".tar.gz")
assert lib.sha256_file(bundle) == "c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db"
with tempfile.TemporaryDirectory(dir="dist") as work:
    lib.safe_extract_tar(bundle, work)
    root, = P(work).iterdir()
    print(sys.version.split()[0], "SHA256SUMS", lib.verify_sha256sums(root))
    m = json.loads((root / "manifest.json").read_bytes())
    assert (m["version"], m["platform"], m["source"]["worktree_dirty"]) == (version, "linux/amd64", False)
    assert m["source"]["commit_sha"] == "f7a4de58d29ab39cdb885daf6d1ec003ea2963a6"
    src = root / m["source"]["archive"]
    assert lib.sha256_file(src) == m["source"]["sha256"]
    lib.assert_safe_source_archive(src)
    with tarfile.open(src) as source:
        assert source.extractfile("scripts/release_lib.py").read() == P("scripts/release_lib.py").read_bytes()
        code = source.extractfile("scripts/verify_release.py").read()
        assert hashlib.sha256(code).hexdigest() == "86ba08a37453991bdaea56920f0d58156e8ccf86e105e47e2f33de352599cd70"
        assert inspect.getsource(current.load_images).encode() in code
        (P(work) / "bundle_verify.py").write_bytes(code)
    sys.path.insert(0, str(P(work).resolve()))
    import bundle_verify as v
    v.verify_reports(root, m)
    assert len(m["images"]) == 4
    refs = {f"act-processor-{n}:{version}" for n in ("api", "frontend", "nginx", "postgres")}
    for im in m["images"]:
        refs.remove(im["reference"])
        path = root / im["archive"]
        assert v.sha256_file(path) == im["sha256"]
        with tarfile.open(path) as t:
            assert len(t.getnames()) == len(set(t.getnames()))
            def blob(d):
                name = d["digest"].replace("sha256:", "blobs/sha256/")
                b = t.extractfile(name).read()
                assert len(b) == d["size"] and d["digest"] == "sha256:" + hashlib.sha256(b).hexdigest()
                return json.loads(b)
            record, = json.load(t.extractfile("manifest.json"))
            desc, = json.load(t.extractfile("index.json"))["manifests"]
            manifest = blob(desc)
            config = blob(manifest["config"])
            assert record["RepoTags"] == [im["reference"]]
            assert manifest["config"]["digest"] == im["image_id"]
            assert record["Config"] == im["image_id"].replace("sha256:", "blobs/sha256/")
            assert (config["os"], config["architecture"]) == (im["os"], im["architecture"]) == ("linux", "amd64")
            assert record["Layers"] == [d["digest"].replace("sha256:", "blobs/sha256/") for d in manifest["layers"]]
            for d, name in zip(manifest["layers"], record["Layers"]):
                with t.extractfile(name) as f:
                    assert "sha256:" + hashlib.file_digest(f, "sha256").hexdigest() == d["digest"]
            print(im["reference"], im["image_id"], "OCI", desc["digest"])
    assert not refs
    with patch.object(v, "run", side_effect=RuntimeError("STOP")) as run, patch.object(v, "inspect_image") as inspect:
        try:
            v.load_images(root, m)
        except RuntimeError as err:
            assert str(err) == "STOP"
        run.assert_called_once_with(["docker", "load", "--platform", "linux/amd64", "--input", root / m["images"][0]["archive"]])
        inspect.assert_not_called()
        print("STOP_BEFORE_DOCKER_OK")
PY
done
```

## Наблюдения

Команда выше завершилась с кодом 0. На Python 3.12.7 и 3.13.0 проверены SHA-256 внешнего архива, 19 записей SHA256SUMS, исходники и отчёты. В обоих случаях получен `STOP_BEFORE_DOCKER_OK`. На момент фиксации затрачено 3 минуты активной работы по 4.017, карточка остаётся в работе.

Локальная машина Ubuntu 22.04.5 x86_64. Команды `docker --host unix:///var/run/docker.sock version --format '{{.Client.Version}} {{.Client.APIVersion}} {{.Server.Version}} {{.Server.APIVersion}}'`, `docker compose version --short` и `docker load --help | grep -- --platform` завершились с кодом 0. Локальные CLI и Engine 29.6.1 поддерживают API 1.55, флаг доступен, Compose 5.3.1. Этот профиль не воспроизводит ограничение API 1.45.

Первая сверка завершилась с кодом 1 при сравнении целого `verify_release.py` из двух ревизий. В main добавлены переменные привязки и порта HTTP для тестового стека. В приведённом выше повторном прогоне проверяется SHA-256 сценария из выпуска и совпадение функции `load_images`. Выполняется именно функция из архива, запуск команды Docker заменён контролируемой остановкой.

В каждом из четырёх tar найдено по одной записи Docker и OCI. Конфигурации соответствуют linux/amd64, имена и Image ID совпали с манифестом выпуска, хеши слоёв совпали с дескрипторами OCI. Ниже приведены SHA-256. Последний столбец относится к манифесту внутри tar. Сравнивать его напрямую с digest из Buildx или исходного реестра нельзя.

| Образ | Image ID | OCI manifest |
| --- | --- | --- |
| api | `5f2425b585a0c0f776f3c52f95b8d170a087f23197ae3854a0685dede4694a44` | `f26f1a9ef16b129b0e2703fb340920edc2c35681cd5815ff5ca648aa4a7c3575` |
| frontend | `6ea899f48795f9bedcfff549399aec42979ed2bf54fb36c2f08addb90a5e7321` | `cde65cd4600bb26ed6ef88c6da8a2b8eda36c3c2b7bafeaf2fc19b10700d4bde` |
| nginx | `ca36b66398b927390c85c132083e0c3d228b6c86dc654d19b3040da9e72a36cc` | `c970e19de4037b996b6049c1bf4f9ff6ca76b5811322d556813a7c5d244a306a` |
| postgres | `8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc` | `300c1ffa935702f353e44508df287e5b14e99e552155c936e7fb9735c084b8d0` |

## Что требуется для закрытия 4.017

1. Определить допустимый профиль пилота по VM-01–03 из [требований](../infrastructure_request.md). Отдельно проверить поддержку ОС и Python, память под нагрузкой, место для одновременного хранения архива, распакованных копий, образов и данных. Свободное место на разных путях одного раздела не суммировать.
2. Для неизменённого выпуска подтвердить поддержку `--platform` и API ≥1.48 у клиента и движка. Если выбран вариант с более ранним API, сначала реализовать проверку всех четырёх архивов до первой загрузки. Отвергать неверные суммы, ссылки, отсутствующие или дублированные записи, лишние теги, неожиданные платформы и расхождения Docker и OCI. Изменение состава поставки потребует нового выпуска.
3. На изолированном Docker выбранной версии подтвердить импорт четырёх образов и соответствие Image ID, платформы и digest с учётом источника. Проверить отказы на синтетических повреждённых и неоднозначных данных. Только после этого переходить к доставке и проверке прав в 4.018.

Текущая проверка относится только к зафиксированному архиву. Она не реализует загрузчик для более раннего API. Загрузки образов, изменения Docker, переноса в контур и установки не было.
