"""Проверка блока этапа 0 из инструкции без сети, реального SSH, Docker и токенов."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[3] / "docs/admin-first-start.md"
STAGE = DOC.read_text().split("## 0. ", 1)[1].split("\n## ", 1)[0]
BLOCK, = re.findall(r"^```bash\n(.*?)^```$", STAGE, re.S | re.M)
REPO = "https://github.com/oleg-belyanin/delta-act-processor"
TAG = "v2026.12.29.2"
ASSET = f"{REPO}/releases/download/{TAG}/act-processor-{TAG}.tar.gz"
CANARY = "PRIVATE_MUST_NOT_LEAK"

# PATH содержит только безопасные утилиты и имитаторы. Даже ошибка в команде
# из Markdown не должна обращаться к действующему ssh, git, Docker или GitHub.
STUB = r'''#!/bin/bash
echo PRIVATE_MUST_NOT_LEAK >&2
case "${0##*/}" in
  ssh)
    [[ "$*" == *StrictHostKeyChecking=yes* && "$*" == *BatchMode=yes* ]] || exit 99
    [[ "$*" == *"ocr.delta.local bash"* && "$*" != *" -l "* ]] || exit 99
    if [[ $SCENARIO == key ]]; then
      [[ "$*" == *"User=private.login"* && "$*" == *"IdentitiesOnly=yes"* ]] || exit 99
    fi
    echo PRIVATE_MUST_NOT_LEAK
    echo 'cpu8=OK PRIVATE_MUST_NOT_LEAK'
    case "$SCENARIO" in
      offline) exit 255 ;;
      partial) echo cpu8=OK; exit 124 ;;
    esac
    exec bash --noprofile --norc -s ;;
  git)
    echo "git $*" >> "$TRACE"
    [[ "$*" == *ls-remote* ]] || exit 99
    printf 'f7a4de58d29ab39cdb885daf6d1ec003ea2963a6\trefs/tags/v2026.12.29.2\n' ;;
  curl)
    echo "curl $*" >> "$TRACE"
    case "${!#}" in
      */v1/models) printf 401 ;;
      *.tar.gz) if [[ $SCENARIO == offline ]]; then exit 28; fi; printf 200 ;;
      *.tar.gz.sha256) printf 200 ;;
      *) exit 99 ;;
    esac ;;
  nslookup) printf 'Address: 10.77.95.68\r\n' ;;
  nproc) echo 8 ;;
  getent)
    if [[ $2 == ocr.delta.local ]]; then echo 10.77.95.68; else echo 10.77.95.88; fi ;;
  ss) if [[ "$*" == *:443 ]]; then echo PRIVATE_MUST_NOT_LEAK; fi ;;
  df) echo '550000000000 10000000000' ;;
  python3) echo 'Python 3.12.7' ;;
  timedatectl) echo yes ;;
  systemctl) [[ $SCENARIO != inactive ]] ;;
  docker)
    case "$*" in
      *'compose version --short') echo 2.20.1 ;;
      'load --help') echo --platform ;;
      *'version --format '*) echo 29.6.1 ;;
      *'info --format '*) echo /var/lib/docker ;;
      *' ps -aq '*) echo PRIVATE_MUST_NOT_LEAK ;;
      *' volume ls '*|*' image ls '*) : ;;
      *) exit 99 ;;
    esac ;;
esac
'''


def run_block(tmp_path, scenario):
    for name in ("bash", "timeout", "grep", "awk", "tr", "uname"):
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in "ssh scp curl git nslookup ss df getent docker python3 nproc timedatectl systemctl".split():
        if scenario == "no_ssh" and name == "ssh":
            continue
        if scenario == "missing" and name in ("docker", "python3"):
            continue
        stub = tmp_path / name
        stub.write_text(STUB)
        stub.chmod(0o700)
    trace = tmp_path / "requests"
    profile = "ocr_ssh=(-o User=private.login -o IdentitiesOnly=yes)\n" if scenario == "key" else ""

    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eu", "-c", profile + BLOCK], cwd=tmp_path, timeout=15,
        env={"PATH": str(tmp_path), "HOME": str(tmp_path), "SCENARIO": scenario, "TRACE": str(trace)},
        text=True, stdin=subprocess.DEVNULL, capture_output=True, check=True,
    )
    assert result.stderr == ""
    output = result.stdout
    assert CANARY not in output and "private.login" not in output
    lines = output.splitlines()
    assert len(lines) == 20 and lines[0] == "BEGIN_STAGE0" and lines[-1] == "END_STAGE0"
    assert all(len(line) < 80 and len(line.split()) == 3 for line in lines[1:-1])
    fields = [field for line in lines[1:-1] for field in line.split()]
    assert len({f.split("=")[0] for f in fields}) == 54
    assert all(re.fullmatch(r"[a-z0-9_]+=(OK|CHECK|UNKNOWN|MISSING|SKIP|TIMEOUT)", f) for f in fields)

    # Фиксируем весь набор сетевых вызовов Git и curl. Данные обследования не передаются.
    head = ("curl -q -sIL --proto =https --proto-redir =https --max-redirs 5 "
            "--connect-timeout 5 --max-time 15 -o /dev/null -w %{http_code} ")
    calls = trace.read_text().splitlines()
    assert calls[:3] == [
        f"git -c credential.helper= ls-remote --exit-code {REPO}.git refs/tags/{TAG}",
        head + ASSET, head + ASSET + ".sha256",
    ]
    if scenario in ("offline", "partial", "no_ssh"):
        assert not calls[3:]
    else:
        assert len(calls) == 4 and calls[3].endswith(" https://llmgate.delta.local:8443/v1/models")
        assert "Authorization" not in calls[3]
    return output


def test_stage0_one_block_and_read_only_vm():
    subprocess.run(["bash", "-n"], input=BLOCK, text=True, check=True)
    remote = BLOCK.split("<<'VM'\n", 1)[1].split("\nVM\n", 1)[0]
    subprocess.run(["bash", "-n"], input=remote, text=True, check=True)
    assert not re.search(r"\b(install|mkdir|touch|rm|restart|start|pull|exec|chmod|chown|tee)\b", remote)
    for forbidden in ("stage0_token", "github_api", "api.github.com", "Authorization:",
                      "--data", "GH_", "clip.exe", "tee ", "git push"):
        assert forbidden not in BLOCK
    assert "login" not in BLOCK and "UpdateHostKeys=no" in BLOCK
    assert ".env" not in BLOCK and "StrictHostKeyChecking=yes" in BLOCK


@pytest.mark.parametrize("profile", ["online", "key"])
def test_stage0_shows_only_statuses(tmp_path, profile):
    out = run_block(tmp_path, profile)
    for item in ("release_tag=OK", "vdi_dns=OK", "ssh_session=OK", "vm_cpu8=OK",
                 "vm_python312=OK", "vm_compose=OK", "vm_engine25=OK", "vm_ocr_dns=OK",
                 "vm_free_443=CHECK", "vm_gateway_401=OK", "vm_no_containers=CHECK",
                 "vm_no_volumes=OK"):
        assert item in out


@pytest.mark.parametrize("scenario,expected", [
    ("offline", ("archive=TIMEOUT", "checksum=OK", "ssh_session=CHECK", "vm_cpu8=SKIP")),
    ("partial", ("ssh_session=TIMEOUT", "vm_cpu8=OK", "vm_engine_access=SKIP")),
    ("missing", ("vm_python3=MISSING", "vm_docker=MISSING", "vm_gateway_401=OK")),
    ("inactive", ("vm_engine_active=CHECK", "vm_engine_access=SKIP")),
    ("no_ssh", ("vdi_ssh=MISSING", "ssh_session=SKIP", "vm_cpu8=SKIP")),
])
def test_stage0_continues_on_errors(tmp_path, scenario, expected):
    out = run_block(tmp_path, scenario)
    for item in expected:
        assert item in out
