"""Проверка блока этапа 0 из инструкции без сети, реального SSH, Docker и токенов."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[3] / "docs/admin-first-start.md"
STAGE = DOC.read_text().split("## 0. ", 1)[1].split("\n## ", 1)[0]
BLOCK, = re.findall(r"^```bash\n(.*?)^```$", STAGE, re.S | re.M)
TOKEN = "github_" + "pat_" + "TEST_ONLY"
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
    [[ "$*" == *ls-remote* ]] || exit 99
    printf 'f7a4de58d29ab39cdb885daf6d1ec003ea2963a6\trefs/tags/v2026.12.29.2\n' ;;
  curl)
    [[ $1 == -q && "$*" != *"TEST_ONLY"* && -z $stage0_token ]] || exit 99
    case "${!#}" in
      https://api.github.com/repos/oleg-belyanin/delta-act-processor/issues)
        [[ "$*" == *'-H @-'* && "$*" != *' -L '* ]] || exit 99
        read -r header
        [[ $header == "Authorization: Bearer github_"'pat_TEST_ONLY' ]] || exit 99
        while [[ $# -gt 1 && $1 != --data-binary ]]; do shift; done
        printf '%s\n' "$2" >> "$REPORT"
        case "$SCENARIO" in
          forbidden) printf 'PRIVATE_MUST_NOT_LEAK\n403' ;;
          lost) exit 28 ;;
          *) printf '{"number":17,"other":"PRIVATE_MUST_NOT_LEAK"}\n201' ;;
        esac ;;
      */v1/models) [[ "$*" != *Authorization* ]] || exit 99; printf 401 ;;
      *.tar.gz) if [[ $SCENARIO == offline ]]; then exit 28; fi; printf 200 ;;
      *) printf 200 ;;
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


def run_block(tmp_path, scenario, token=TOKEN):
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
    report = tmp_path / "posted"
    profile = "ocr_ssh=(-o User=private.login -o IdentitiesOnly=yes)\n" if scenario == "key" else ""

    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eu", "-c", profile + BLOCK], cwd=tmp_path, timeout=15,
        env={"PATH": str(tmp_path), "HOME": str(tmp_path), "SCENARIO": scenario, "REPORT": str(report)},
        text=True, input=f"{token}\n", capture_output=True, check=True,
    )
    assert result.stderr == ""
    output = result.stdout
    assert CANARY not in output and TOKEN not in output and "private.login" not in output
    summary = output.split("BEGIN_STAGE0\n")[1].split("\nEND_STAGE0")[0]
    assert all(re.fullmatch(r"[a-z0-9_]+=(OK|CHECK|UNKNOWN|MISSING|SKIP|TIMEOUT)", row)
               for row in summary.splitlines())
    if token == TOKEN:
        payload = json.loads(report.read_text())
        assert payload == {"title": "[OCR stage 0] v2026.12.29.2", "body": f"```text\n{summary}\n```"}
    else:
        assert not report.exists()
    return output


def test_stage0_one_block_and_read_only_vm():
    subprocess.run(["bash", "-n"], input=BLOCK, text=True, check=True)
    remote = BLOCK.split("<<'VM'\n", 1)[1].split("\nVM\n", 1)[0]
    subprocess.run(["bash", "-n"], input=remote, text=True, check=True)
    assert not re.search(r"\b(install|mkdir|touch|rm|restart|start|pull|exec|chmod|chown|tee)\b", remote)
    assert "stage0_token" not in remote and "api.github.com" not in remote
    assert "login" not in BLOCK and "UpdateHostKeys=no" in BLOCK
    assert ".env" not in BLOCK and "StrictHostKeyChecking=yes" in BLOCK


@pytest.mark.parametrize("profile", ["online", "key"])
def test_stage0_publishes_only_statuses(tmp_path, profile):
    out = run_block(tmp_path, profile)
    for item in ("release_tag=OK", "vdi_dns=OK", "ssh_session=OK", "vm_cpu8=OK",
                 "vm_python312=OK", "vm_compose=OK", "vm_engine25=OK", "vm_ocr_dns=OK",
                 "vm_free_443=CHECK", "vm_gateway_401=OK", "vm_no_containers=CHECK",
                 "vm_no_volumes=OK", "GH_CREATED https://github.com/oleg-belyanin/delta-act-processor/issues/17"):
        assert item in out


@pytest.mark.parametrize("scenario,expected", [
    ("offline", ("archive=TIMEOUT", "checksum=OK", "ssh_session=CHECK", "vm_cpu8=SKIP", "GH_CREATED")),
    ("partial", ("ssh_session=TIMEOUT", "vm_cpu8=OK", "vm_engine_access=SKIP", "GH_CREATED")),
    ("missing", ("vm_python3=MISSING", "vm_docker=MISSING", "vm_gateway_401=OK", "GH_CREATED")),
    ("inactive", ("vm_engine_active=CHECK", "vm_engine_access=SKIP", "GH_CREATED")),
    ("forbidden", ("END_STAGE0", "GH_HTTP=403")),
    ("lost", ("END_STAGE0", "GH_UNCONFIRMED")),
])
def test_stage0_continues_on_errors(tmp_path, scenario, expected):
    out = run_block(tmp_path, scenario)
    for item in expected:
        assert item in out


@pytest.mark.parametrize("token,status", [("", "GH_SKIPPED"), ("invalid", "GH_TOKEN_FORMAT")])
def test_stage0_local_only(tmp_path, token, status):
    out = run_block(tmp_path, "no_ssh", token)
    assert "ssh_session=SKIP" in out and "END_STAGE0" in out and status in out
