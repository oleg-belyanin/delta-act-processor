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
    for name in "bash awk sha256sum cat mktemp".split():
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
