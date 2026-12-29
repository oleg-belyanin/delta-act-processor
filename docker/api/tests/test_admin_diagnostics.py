"""Проверки 0.2, 0.3 и 4 из инструкции без доступа к сети, sudo и Docker."""
import http.client
import re
import shutil
import socket
import ssl
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()
BLOCKS = re.findall(r"^```bash\n(.*?)^```$", DOC, re.S | re.M)
NETWORK, = (b for b in BLOCKS if "BEGIN_STAGE0_NETWORK" in b)
PRIV, = (b for b in BLOCKS if "BEGIN_STAGE0_PRIV" in b)
HTTPS, = (b for b in BLOCKS if "--resolve ocr.delta.local" in b)
GATEWAY, = (b for b in BLOCKS if "MODELS_NO_KEY" in b)

STUB = r'''#!/bin/bash
case "${0##*/}" in
  ssh)
    [[ $* == *'StrictHostKeyChecking=yes'* && $* == *'Hostname=10.77.95.68'* &&
       $* == *'ForwardAgent=no'* && $* == *'BatchMode=yes'* ]] || exit 99
    case "$CASE" in
      offline) exit 255 ;;
      noise) echo PRIVATE ;;
      *) echo 401 ;;
    esac ;;
  curl)
    [[ $1 == -q && $* != *--insecure* && $* != *' -k '* ]] || exit 99
    case "${!#}" in
      https://github.com/*/releases/tag/*) echo '200 0' ;;
      https://github.com/*/releases/download/*.sha256)
        if [[ $CASE == timeout ]]; then echo '000 1'; exit 28; fi
        echo '200 1' ;;
      https://ocr.delta.local/*)
        [[ $* == *'--resolve ocr.delta.local:443:10.77.95.68'* ]] || exit 99
        peer=10.77.95.68 http=200 size=123 mime=application/json
        case "${!#}" in
          */v2/docs) mime='text/html; charset=utf-8' ;;
          *.js) mime='text/javascript; charset=utf-8' ;;
        esac
        case "$CASE" in
          tls) exit 60 ;;
          wrong_peer) peer=192.0.2.1 ;;
          empty) size=0 ;;
          redirect) http=302 ;;
          type) mime=PRIVATE ;;
        esac
        echo "$peer $http $size $mime" ;;
      *) exit 99 ;;
    esac ;;
  sudo)
    if [[ $1 == -v ]]; then [[ $CASE != denied ]]; exit; fi
    [[ $1 == -n ]] || exit 99
    shift
    case "$1" in
      test) shift; test "$@" ;;
      openssl) exec "$@" ;;
      df) printf 'avail\n10737418240\n' ;;
      docker)
        [[ $CASE != forbidden ]] || exit 1
        case "$*" in
          *' version --format '*) echo '28.0.1 1.48 1.48' ;;
          *' compose version --short') echo 2.30.0 ;;
          *' info --format '*) echo /PRIVATE ;;
          *' ps -aq '*) echo PRIVATE ;;
          *' volume ls '*|*' image ls '*) : ;;
          *) exit 99 ;;
        esac ;;
      *) exit 99 ;;
    esac ;;
  systemctl) [[ $CASE != inactive ]] ;;
esac
'''


def run(tmp_path, block, scenario):
    for name in "timeout openssl date awk grep".split():
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in "ssh sudo curl systemctl".split():
        path = tmp_path / name
        path.write_text(STUB)
        path.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eu", "-c", block.replace("/srv/act-pki", "./pki")],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), CASE=scenario, SSL_CERT_FILE="./pki/server.crt"),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
    )
    assert not result.stderr and "PRIVATE" not in result.stdout
    return result.returncode, result.stdout.splitlines()


@pytest.mark.parametrize("scenario,expected", [
    ("timeout", ["RELEASE_SUM=000 REDIRECTS=1 CURL_EXIT=28", "GATEWAY_NO_KEY=401"]),
    ("offline", ["GATEWAY_NO_KEY=UNKNOWN", "SSH_EXIT=255"]),
    ("noise", ["GATEWAY_NO_KEY=UNKNOWN", "SSH_EXIT=0"]),
])
def test_network(tmp_path, scenario, expected):
    rc, lines = run(tmp_path, NETWORK, scenario)
    assert rc == 0 and lines[0] == "BEGIN_STAGE0_NETWORK" and lines[-1] == "END_STAGE0_NETWORK"
    assert "RELEASE_PAGE=200 REDIRECTS=0 CURL_EXIT=0" in lines and set(expected) <= set(lines)


@pytest.mark.parametrize("error,expected", [
    (None, "401"), (ssl.SSLError(), "TLS"), (socket.gaierror(), "DNS"), (TimeoutError(), "TIMEOUT"),
])
def test_gateway_probe(error, expected, capsys):
    for block in (NETWORK, GATEWAY) if not error else (NETWORK,):
        code = block.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with patch("ssl.create_default_context") as ctx, patch("os.access", return_value=False), \
                patch.object(http.client, "HTTPSConnection") as https:
            conn = https.return_value
            conn.getresponse.side_effect = error
            conn.getresponse.return_value.status = 401
            exec(code, {})
            ctx.assert_called_once_with(cafile=None if block == NETWORK else "config/gateway-ca.pem")
            assert https.call_args.args == ("llmgate.delta.local", 8443)
            assert https.call_args.kwargs["context"] == ctx.return_value
            conn.request.assert_called_once_with("GET", "/v1/models")
            assert capsys.readouterr().out.strip() == expected


@pytest.mark.parametrize("scenario,expected", [
    ("denied", {"SUDO=UNKNOWN"}),
    ("inactive", {"CERT=MISSING KEY=MISSING CA=MISSING", "SUDO_ENGINE=SKIP"}),
    ("forbidden", {"SUDO_ENGINE=UNKNOWN", "VOLUMES=UNKNOWN", "IMAGES=UNKNOWN"}),
])
def test_priv_errors(tmp_path, scenario, expected):
    rc, lines = run(tmp_path, PRIV, scenario)
    assert rc == 0 and lines[0] == "BEGIN_STAGE0_PRIV" and lines[-1] == "END_STAGE0_PRIV"
    assert expected <= set(lines)


@pytest.mark.parametrize("ip,expected", [("10.77.95.68", "OK"), ("10.77.95.6", "CHECK")])
def test_priv_synthetic_certificate(tmp_path, ip, expected):
    (tmp_path / "pki").mkdir()
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=PRIVATE", "-addext", f"subjectAltName=DNS:ocr.delta.local,IP:{ip}",
        "-keyout", "pki/server.key", "-out", "pki/server.crt",
    ], cwd=tmp_path, check=True, capture_output=True)
    rc, lines = run(tmp_path, PRIV, "ok")
    assert rc == 0 and {
        "CERT=PRESENT KEY=PRESENT CA=MISSING", "CERT_TIME=OK", "SAN_DNS=OK", f"SAN_IP={expected}",
        "VM_CHAIN=OK", "SUDO_ENGINE=28.0.1 API=1.48 CLIENT_API=1.48", "SUDO_COMPOSE=2.30.0",
        "DOCKER_FREE_GiB=10.00", "CONTAINERS=FOUND", "VOLUMES=NONE", "IMAGES=NONE",
    } <= set(lines)


@pytest.mark.parametrize("scenario", ["ok", "tls", "wrong_peer", "empty", "redirect", "type"])
def test_https_from_vdi(tmp_path, scenario):
    rc, lines = run(tmp_path, HTTPS, scenario)
    if scenario == "ok":
        assert rc == 0 and lines == [
            "/health 200 application/json 123", "/v2/docs 200 text/html 123",
            "/v2/docs/rapidoc-15.0.0.min.js 200 text/javascript 123", "/v2/openapi.json 200 application/json 123",
        ]
    else:
        assert rc != 0 and lines == ["/health CURL_EXIT=60" if scenario == "tls" else "/health HTTPS_CHECK_FAILED"]
