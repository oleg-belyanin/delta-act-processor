"""Прогон команд из инструкции без сети, реального SSH и установки."""
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()
BLOCKS = re.findall(r"^```bash\n(.*?)^```$", DOC, re.S | re.M)
TRANSFER, = (b for b in BLOCKS if "TRANSFER_OK" in b)
VERIFY, = (b for b in BLOCKS if "MANIFEST_OK" in b)
PLATFORM, = (b for b in BLOCKS if "GATEWAY_UNKNOWN" in b)
TAG = "v2026.12.29.2"
REV = "f7a4de58d29ab39cdb885daf6d1ec003ea2963a6"
SUM = "c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db"
TEST_SUM = hashlib.sha256(b"synthetic").hexdigest()


def test_blocks_and_release_pins():
    for block in BLOCKS:
        subprocess.run(["bash", "-n"], input=block, text=True, check=True)
        for code in re.findall(r"<<'PY'\n(.*?)\nPY\n", block, re.S):
            compile(code, "<admin-first-start>", "exec")
    for block in TRANSFER, VERIFY:
        for var, value in (("v", TAG), ("rev", REV), ("sum", SUM)):
            assert f"  {var}={value}\n" in block
        assert "sha256sum -c -" in block
    assert VERIFY.index("sha256sum -c -") < VERIFY.index("tar -xzf")
    assert not re.search(r"попросите|обратитесь|уточните у|получите у|сообщите|логин:|SSH login:", DOC, re.I)


STUB = r'''#!/bin/bash
case "${0##*/}" in
  git)
    [[ "$*" == *"ls-remote --exit-code https://github.com/oleg-belyanin/delta-act-processor.git refs/tags/$TAG refs/tags/$TAG^{}" ]] || exit 99
    case "$CASE" in
      no_tag) exit 2 ;;
      wrong_tag) printf '%040d\trefs/tags/%s\n' 1 "$TAG" ;;
      annotated) printf '%040d\trefs/tags/%s\n%s\trefs/tags/%s^{}\n' 1 "$TAG" "$REV" "$TAG" ;;
      *) printf '%s\trefs/tags/%s\n' "$REV" "$TAG" ;;
    esac ;;
  curl)
    [[ "$1" == -q && "$*" == *"--proto =https --proto-redir =https"* ]] || exit 99
    while [[ $# -gt 1 && $1 != -o ]]; do shift; done
    b="act-processor-$TAG.tar.gz"
    [[ $3 == "https://github.com/oleg-belyanin/delta-act-processor/releases/download/$TAG/$2" ]] || exit 99
    if [[ $2 == "$b.sha256" ]]; then
      [[ $CASE != wrong_sum ]] || SUM=0
      printf '%s  %s\n' "$SUM" "$b" > "$2"
    elif [[ $2 == "$b" ]]; then
      [[ $CASE != missing_asset ]] || exit 22
      printf synthetic > "$2"
      if [[ $CASE == corrupt ]]; then printf X >> "$2"; fi
    else exit 99; fi ;;
  ssh|scp)
    echo "${0##*/}" >> "$TRACE"
    if [[ $CASE == key ]]; then
      [[ "$*" == *"User=test.operator"* && "$*" == *"IdentitiesOnly=yes"* ]] || exit 99
    fi
    [[ "$*" == *StrictHostKeyChecking=yes* && "$*" == *BatchMode=yes* &&
       "$*" == *UpdateHostKeys=no* && "$*" == *ForwardAgent=no* ]] || exit 99
    case "$*" in
      *'echo PREFLIGHT_OK'*) exit 0 ;;
      *'bash -seuo pipefail') exec bash -seuo pipefail ;;
      *'mkdir act-inbox') [[ $CASE != untrusted ]] || exit 255 ;;
      *'ocr.delta.local:act-inbox/') [[ $CASE != scp_error ]] || exit 1 ;;
      *) exit 99 ;;
    esac ;;
  docker)
    case "$1" in
      ps) echo abcd ;;
      logs)
        echo '10.77.95.68 - - [date zone] "POST /v1/chat/completions HTTP/1.1" 200 PRIVATE'
        echo '10.77.95.68 - - [date zone] "POST /v1/chat/completions HTTP/1.1" 401 PRIVATE'
        echo '192.0.2.1 - - [date zone] "POST /v1/chat/completions HTTP/1.1" 200 PRIVATE' ;;
      *) exit 1 ;;
    esac ;;
esac
'''


def run(tmp_path, block, scenario):
    for name in "bash awk sha256sum cat mktemp rm rmdir".split():
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in "git curl ssh scp docker".split():
        stub = tmp_path / name
        stub.write_text(STUB)
        stub.chmod(0o700)
    trace = tmp_path / "trace"
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", block.replace(SUM, TEST_SUM)],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), TMPDIR=str(tmp_path), CASE=scenario,
                              TRACE=str(trace), TAG=TAG, REV=REV, SUM=TEST_SUM),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
    )
    return result, trace.read_text().splitlines() if trace.exists() else []


@pytest.mark.parametrize("scenario", ["simple", "annotated", "key"])
def test_transfer(tmp_path, scenario):
    profile = "ocr_ssh=(-o User=test.operator -o IdentitiesOnly=yes)\n" if scenario == "key" else ""
    result, trace = run(tmp_path, profile + TRANSFER, scenario)
    assert result.returncode == 0 and trace == ["ssh", "scp"]
    assert f"TRANSFER_OK {TAG} {REV} {TEST_SUM}" in result.stdout


@pytest.mark.parametrize("scenario,expected", [
    ("no_tag", []), ("wrong_tag", []), ("missing_asset", []), ("wrong_sum", []),
    ("corrupt", []), ("untrusted", ["ssh"]), ("scp_error", ["ssh", "scp"]),
])
def test_transfer_stops_on_error(tmp_path, scenario, expected):
    result, trace = run(tmp_path, TRANSFER, scenario)
    assert result.returncode and "TRANSFER_OK" not in result.stdout and trace == expected


def test_platform_filters_local_logs(tmp_path):
    result, trace = run(tmp_path, PLATFORM, "platform")
    assert trace == ["ssh", "ssh"]
    assert result.stdout.splitlines() == ["OCR_CHAT_HTTP_200_15M 1", "VLLM_UNKNOWN"]
    assert not result.stderr


@pytest.mark.parametrize("scenario", ["ok", "tag", "badfile", "missing", "corrupt", "symlink", "empty"])
def test_browser_transfer(tmp_path, scenario):
    b = f"act-processor-{TAG}.tar.gz"
    folder = tmp_path / "test downloads"
    folder.mkdir()
    (folder / b).write_bytes(b"synthetic" if scenario != "corrupt" else b"other")
    if scenario == "symlink":
        (folder / b).rename(folder / "other")
        (folder / b).symlink_to("other")
    if scenario != "missing":
        (folder / (b + ".sha256")).write_text(f"{TEST_SUM}  {b if scenario != 'badfile' else 'other'}\n")
    sha = REV if scenario != "tag" else "0" * 40
    profile = f'ocr_release_dir="{folder}"\nocr_release_rev="{sha}"\n'
    if scenario == "empty":
        profile = 'ocr_release_dir=""\n'
    result, trace = run(tmp_path, profile + TRANSFER, "no_tag")
    if scenario == "ok":
        assert trace == ["ssh", "scp"] and result.returncode == 0
        assert f"TRANSFER_OK {TAG} {REV} {TEST_SUM}" in result.stdout
    else:
        assert trace == [] and result.returncode and "TRANSFER_OK" not in result.stdout


@pytest.mark.parametrize("case", ["ok", "wrong_tag", "corrupt", "denied"])
def test_browser_preflight_does_not_transfer(tmp_path, case):
    preflight, = (b for b in BLOCKS if "BROWSER_RELEASE_OK" in b)
    remote = preflight.split("<<'REMOTE'\n", 1)[1].split("\nREMOTE\n", 1)[0]
    subprocess.run(["bash", "-n"], input=remote, text=True, check=True)
    subprocess.run(["bash", "-n"], input=remote.split("<<'PREFLIGHT'\n")[1].removesuffix("\nPREFLIGHT"),
                   text=True, check=True)
    for name in "cat sha256sum awk".split():
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in ("ssh", "scp"):
        file = tmp_path / name
        file.write_text('#!/bin/bash\necho "${0##*/}" >> calls\n[[ $CASE != denied ]]\n')
        file.chmod(0o700)
    b = f"act-processor-{TAG}.tar.gz"
    (tmp_path / b).write_bytes(b"synthetic" if case != "corrupt" else b"other")
    (tmp_path / (b + ".sha256")).write_text(f"{TEST_SUM}  {b}\n")
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", preflight.replace(SUM, TEST_SUM)],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), CASE=case, ocr_release_dir=str(tmp_path),
                              ocr_release_rev=REV if case != "wrong_tag" else "0" * 40),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
    )
    assert (result.returncode == 0) == (case == "ok")
    if case in ("ok", "denied"):
        assert "BROWSER_RELEASE_OK" in result.stdout
        assert (tmp_path / "calls").read_text().splitlines() == ["ssh"]
    else:
        assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("scenario", ["simple", "wrong_tag", "missing_asset", "wrong_sum", "corrupt"])
def test_direct_preflight_verifies_both_assets(tmp_path, scenario):
    block, = (b for b in BLOCKS if "BROWSER_RELEASE_OK" in b)
    result, trace = run(tmp_path, block, scenario)
    assert (result.returncode == 0) == (scenario == "simple")
    assert trace == (["ssh"] if scenario == "simple" else [])
    assert ("RELEASE_TAG_OK" in result.stdout) == (scenario == "simple")
    assert not list(tmp_path.glob("tmp.*"))


@pytest.mark.parametrize("denied,expected", [
    ("sudo", ["sudo"]),
    ("compose", ["sudo", "compose"]),
    ("python", ["sudo", "compose", "python"]),
    ("none", ["sudo", "compose", "python"]),
])
def test_vm_preflight_requires_permissions(tmp_path, denied, expected):
    """Исполняем удалённую часть шага 1 без SSH, системного sudo и сокета хоста."""
    block, = (b for b in BLOCKS if "BROWSER_RELEASE_OK" in b)
    remote = block.split("<<'REMOTE'\n", 1)[1].split("\nREMOTE\n", 1)[0]
    remote = remote.replace("/srv/act-", "$HOME/act-").replace("/var/run/docker.sock", "$HOME/docker.sock")
    for name in ("bash", "cut", "sort"):
        (tmp_path / name).symlink_to(shutil.which(name))
    # Имитируем и env, чтобы env -i не переключил PATH на системные программы.
    stub = r'''#!/bin/bash
case "${0##*/}" in
    uname) echo 'Linux x86_64' ;;
    nproc) echo 8 ;;
    timedatectl) echo yes ;;
    getent) echo '10.77.95.68 STREAM' ;;
    ss|systemctl) exit 0 ;;
    env)
        [[ "$*" == "-i PATH="*" sudo -n -- docker --host unix://$HOME/docker.sock compose version --short" ]] || exit 99
        step=compose ;;
    sudo)
        case "$*" in
            -v) step=sudo ;;
            "-n python3 -IBS - $HOME") step=python ;;
            *) exit 99 ;;
        esac ;;
esac
if [[ -n $step ]]; then
    echo "$step" >> calls
    [[ $step != "$DENIED" ]] || exit 1
fi
'''
    for name in "uname nproc timedatectl getent ss systemctl env sudo".split():
        file = tmp_path / name
        file.write_text(stub)
        file.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c", remote],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), HOME=str(tmp_path), DENIED=denied),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
    )
    assert (tmp_path / "calls").read_text().splitlines() == expected
    assert result.returncode == (0 if denied == "none" else 1)
    assert ("PREFLIGHT_OK" in result.stdout.splitlines()) == (denied == "none")
