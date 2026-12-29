"""Блок 0.1 из инструкции. Только изолированные команды и синтетические данные."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()
STAGE = DOC.split("## 0.1. ", 1)[1].split("\n## ", 1)[0]
BLOCK, = re.findall(r"^```bash\n(.*?)^```$", STAGE, re.S | re.M)
REMOTE = BLOCK.split("<<'VM'\n", 1)[1].split("\nVM\n", 1)[0]
TAG = "v2026.12.29.2"
SUM = "c4bd9f8830660e7cf5207315655d71d79ab2ecf8285f1c6ad28108c8921cf5db"
STUB = r'''#!/bin/bash
echo PRIVATE_SENTINEL >&2
case "${0##*/}" in
  powershell.exe)
    [[ "$*" == *"GetHostAddresses"* && "$*" == *"ocr.delta.local"* ]] || exit 99
    printf 'OK\r\n' ;;
  curl)
    echo "$*" >> "$TRACE"
    case "$CASE" in
      timeout) printf '\n000'; exit 28 ;;
      proxy) printf 'PRIVATE_SENTINEL\n200' ;;
      crlf) printf '%s  act-processor-%s.tar.gz\r\n\r\n200' "$SUM" "$TAG" ;;
      *) printf '%s  act-processor-%s.tar.gz\n\n200' "$SUM" "$TAG" ;;
    esac ;;
  ssh)
    [[ "$*" == *"User=test.operator"* && "$*" == *"BatchMode=yes"* &&
       "$*" == *"StrictHostKeyChecking=yes"* && "$*" == *"ForwardAgent=no"* &&
       "$*" == *"UpdateHostKeys=no"* && "$*" == *"ocr.delta.local bash"* ]] || exit 99
    echo PRIVATE_SENTINEL
    [[ $CASE != disconnected ]] || exit 255
    exec bash --noprofile --norc -s ;;
  python3) echo 'Python 3.12.7' ;;
  df) printf 'size avail\n500000000000 10737418240\n' ;;
  systemctl) [[ $CASE != inactive ]] ;;
  docker)
    [[ $DOCKER_CONFIG == /proc && -z $DOCKER_HOST ]] || exit 99
    case "$*" in
      --version) echo 'Docker version 28.0.1, build PRIVATE_SENTINEL' ;;
      'load --help') if [[ $CASE == legacy ]]; then echo usage; else echo --platform; fi ;;
      '--host unix:///var/run/docker.sock version --format ENGINE={{.Server.Version}} API={{.Server.APIVersion}} CLIENT_API={{.Client.APIVersion}}')
        echo version >> "$TRACE"
        [[ $CASE != denied ]] || exit 1
        echo 'ENGINE=28.0.1 API=1.48 CLIENT_API=1.48' ;;
      *) exit 99 ;;
    esac ;;
esac
'''


def run(tmp_path, scenario):
    for name in ("bash", "timeout", "awk"):
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in ("powershell.exe", "ssh", "curl", "docker", "python3", "df", "systemctl"):
        if scenario == "missing" and name in ("powershell.exe", "docker", "python3"):
            continue
        path = tmp_path / name
        path.write_text(STUB)
        path.chmod(0o700)
    (tmp_path / "os").write_text('ID=test-linux\nVERSION_ID="24.04"\nNAME=PRIVATE_SENTINEL\n')
    (tmp_path / "ram").write_text("MemTotal: 33554432 kB\n")
    (tmp_path / "pki").mkdir()
    (tmp_path / "pki/server.crt").write_text("PRIVATE_SENTINEL")
    script = (BLOCK.replace("/etc/os-release", "./os").replace("/proc/meminfo", "./ram")
              .replace("/srv/act-pki", "./pki"))
    trace = tmp_path / "calls"
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eu", "-c",
         "ocr_ssh=(-o User=test.operator)\n" + script],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), HOME=str(tmp_path), CASE=scenario,
                               DOCKER_HOST="unused", TRACE=str(trace), TAG=TAG, SUM=SUM),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=True,
    )
    lines = result.stdout.splitlines()
    assert not result.stderr and "PRIVATE_SENTINEL" not in result.stdout and "test.operator" not in result.stdout
    assert lines[0] == "BEGIN_STAGE0_DETAIL" and lines[-1] == "END_STAGE0_DETAIL"
    calls = trace.read_text().splitlines()
    assert calls[0] == (
        "-q -fsSL --proto =https --proto-redir =https --max-redirs 5 --connect-timeout 8 "
        r"--max-time 30 --max-filesize 4096 -w \n%{http_code} "
        f"https://github.com/oleg-belyanin/delta-act-processor/releases/download/{TAG}/act-processor-{TAG}.tar.gz.sha256"
    )
    assert calls[1:] == ([] if scenario in ("inactive", "disconnected", "missing") else ["version"])
    return lines


def test_detail_read_only():
    subprocess.run(["bash", "-n"], input=REMOTE, text=True, check=True)
    assert not re.search(r"\b(sudo|install|mkdir|touch|rm|restart|start|pull|chmod|chown|tee)\b", REMOTE)
    assert "docker load --help" in REMOTE and "docker load " not in REMOTE.replace("docker load --help", "")
    for forbidden in ("stage0_token", "Authorization:", "api.github.com", "--data", "clip.exe", ".env"):
        assert forbidden not in BLOCK


@pytest.mark.parametrize("scenario", ["online", "crlf"])
def test_detail_fields(tmp_path, scenario):
    lines = run(tmp_path, scenario)
    assert {"VDI_DNS=OK", "CHECKSUM_GET=200 CURL_EXIT=0", "CHECKSUM_FILE=OK", "ID=test-linux",
            "VERSION_ID=24.04", "RAM_GiB=32.00", "SRV_GB=500.00 FREE_GiB=10.00",
            "Python 3.12.7", "server.crt=PRESENT", "server.key=CHECK", "ca.pem=CHECK",
            "CLI=28.0.1", "PLATFORM=YES", "ENGINE=28.0.1 API=1.48 CLIENT_API=1.48",
            "SSH_EXIT=0"} <= set(lines)


@pytest.mark.parametrize("scenario,expected", [
    ("timeout", {"CHECKSUM_GET=000 CURL_EXIT=28", "CHECKSUM_FILE=UNKNOWN", "SSH_EXIT=0"}),
    ("proxy", {"CHECKSUM_FILE=MISMATCH", "PLATFORM=YES"}),
    ("disconnected", {"CHECKSUM_FILE=OK", "SSH_EXIT=255"}),
    ("inactive", {"ENGINE=SKIP", "CLI=28.0.1"}),
    ("denied", {"ENGINE=UNAVAILABLE", "PLATFORM=YES"}),
    ("legacy", {"PLATFORM=NO", "SSH_EXIT=0"}),
    ("missing", {"VDI_DNS=UNAVAILABLE", "PLATFORM=UNKNOWN", "ENGINE=UNAVAILABLE"}),
])
def test_detail_failures(tmp_path, scenario, expected):
    assert expected <= set(run(tmp_path, scenario))
