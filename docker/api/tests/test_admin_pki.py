"""Запускаем ровно те блоки, которые администраторы вставляют в Git Bash."""
import http.client
import re
import shutil
import ssl
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOC = (ROOT / "docs/admin-first-start.md").read_text()


def block(section):
    text = DOC.split(f"## {section}. ", 1)[1].split("\n## ", 1)[0]
    code, = re.findall(r"^```bash\n(.*?)^```$", text, re.S | re.M)
    return code


PKI, GATEWAY = block("0.4"), block("0.5")
STUB = r'''#!/bin/bash
echo PRIVATE >&2
case "${0##*/}" in
  powershell.exe)
    [[ $MSYS2_ARG_CONV_EXCL == '*' && $* == *'Get-ChildItem'* && $* == *'delta-AUS-CA'* ]] || exit 99
    printf 'LocalMachine_Root=FOUND_VALID\r\nLocalMachine_CA=NOT_FOUND\r\nCurrentUser_CA=OUT_OF_DATE\r\nCurrentUser_Root=PRIVATE\n'
    if [[ $CASE == error ]]; then exit 1; fi ;;
  certutil.exe)
    [[ "$*" == '-ADCA delta-AUS-CA' ]] || exit 99
    if [[ $CASE == error ]]; then exit 124; fi
    echo "PRIVATE delta-AUS-CA" ;;
  ssh)
    [[ $* == *'StrictHostKeyChecking=yes'* && $* == *'Hostname=10.77.95.68'* &&
       $* == *'ForwardAgent=no'* && $* == *'BatchMode=yes'* && $* == *'python3 -IBS -'* ]] || exit 99
    [[ $CASE != error ]] || exit 255
    echo PRIVATE
    echo FILE=PRIVATE
    printf 'PORT_18080=FREE\r\nSYSTEM=VERIFY_18\r\nFILE=CA_UNAVAILABLE\r\n' ;;
esac
'''


@pytest.mark.parametrize("scenario", ["ok", "error", "missing"])
def test_filtered_summary(tmp_path, scenario):
    for name in ("timeout", "awk"):
        (tmp_path / name).symlink_to(shutil.which(name))
    if scenario != "missing":
        for name in ("certutil.exe", "powershell.exe", "ssh"):
            stub = tmp_path / name
            stub.write_text(STUB)
            stub.chmod(0o700)
    for code in (PKI, GATEWAY):
        assert not re.search(r"\b(sudo|install|mkdir|touch|rm|restart|chmod|tee|clip|curl|git)\b", code)
        result = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-eu", "-c", code],
            env=dict(PATH=str(tmp_path), CASE=scenario), cwd=tmp_path, check=True,
            text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
        )
        lines = result.stdout.splitlines()
        assert "PRIVATE" not in result.stdout and not result.stderr
        if code == PKI:
            assert lines[0] == "BEGIN_PKI_DISCOVERY" and lines[-1] == "END_PKI_DISCOVERY"
            assert "CurrentUser_Root=UNKNOWN" in lines and "certreq.exe=MISSING" in lines
            if scenario == "ok":
                assert {"LocalMachine_Root=FOUND_VALID", "LocalMachine_CA=NOT_FOUND",
                        "CurrentUser_CA=OUT_OF_DATE", "AD_CA=FOUND"} <= set(lines)
            else:
                assert "LocalMachine_Root=UNKNOWN" in lines
                assert ("AD_CA=TIMEOUT" if scenario == "error" else "AD_CA=UNKNOWN") in lines
        else:
            assert lines[0] == "BEGIN_GATEWAY_TLS" and lines[-1] == "END_GATEWAY_TLS"
            if scenario == "ok":
                assert lines[1:-1] == ["PORT_18080=FREE", "SYSTEM=VERIFY_18", "FILE=CA_UNAVAILABLE", "SSH_EXIT=0"]
            else:
                assert lines[1:-1] == ["SSH_EXIT=255" if scenario == "error" else "SSH_EXIT=127"]


@pytest.mark.parametrize("failure,expected", [(None, "HTTP_401"), (ssl.SSLError(), "TLS_ERROR"),
                                              (TimeoutError(), "TIMEOUT"), (OSError(), "CONNECT_ERROR"),
                                              (ssl.SSLCertVerificationError(), "VERIFY_62")])
def test_probe(failure, expected, capsys):
    code = GATEWAY.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    if isinstance(failure, ssl.SSLCertVerificationError):
        failure.verify_code = 62
    with patch.object(http.client, "HTTPSConnection") as https, patch("ssl.create_default_context") as ctx, \
            patch("subprocess.check_output", return_value=b"PRIVATE"):
        ctx.side_effect = [object(), PermissionError()]
        https.return_value.getresponse.side_effect = failure
        https.return_value.getresponse.return_value.status = 401
        exec(code, {})
        assert ctx.call_args_list[0].kwargs == {"cafile": None}
        assert ctx.call_args_list[1].kwargs == {"cafile": "/srv/act-pki/ca.pem"}
        assert https.call_args.args == ("llmgate.delta.local", 8443)
        https.return_value.request.assert_called_once_with("GET", "/v1/models")
        assert capsys.readouterr().out.splitlines() == ["PORT_18080=BUSY", "SYSTEM=" + expected, "FILE=CA_UNAVAILABLE"]


def test_http_config_matches_manual():
    for marker, filename in (("HTTP_NGINX", "docker/nginx/http-api.conf"), ("HTTP_COMPOSE", "docker-compose.http.yml")):
        actual = DOC.split(f"<<'{marker}'\n", 1)[1].split(f"\n{marker}\n", 1)[0]
        assert actual + "\n" == (ROOT / filename).read_text()
    assert "HTTP_API_BIND_IP=10.77.95.68" in DOC
    assert "http://llmgate" not in DOC


@pytest.mark.parametrize("scenario", ["ok", "redirect", "ui", "open", "timeout"])
def test_http_summary(tmp_path, scenario):
    code, = (b for b in re.findall(r"^```bash\n(.*?)^```$", DOC, re.S | re.M) if "HTTP_API_OK" in b)
    curl = tmp_path / "curl"
    curl.write_text(r"""#!/bin/bash
[[ $1 == -q && $* != *Authorization* && ${!#} == http://10.77.95.68:18080/* ]] || exit 99
case "$CASE" in
  timeout) exit 28 ;;
  redirect) echo 308; exit ;;
esac
case "${!#}" in
  */TEST-AUTH) if [[ $CASE == open ]]; then echo 200; else echo 401; fi ;;
  */v2/docs|*/v2/openapi.json|*/health|*/rapidoc-15.0.0.min.js) echo 200 ;;
  */|*/api/auth/login|*/docs) if [[ $CASE == ui ]]; then echo 200; else echo 404; fi ;;
  *) exit 99 ;;
esac
""")
    curl.chmod(0o700)
    result = subprocess.run(["/bin/bash", "-c", code], cwd=tmp_path, env=dict(PATH=str(tmp_path), CASE=scenario),
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
    assert (result.returncode == 0) == (scenario == "ok")
    assert ("HTTP_API_OK" in result.stdout) == (scenario == "ok")
    if scenario == "ok":
        assert [line.split()[-1] for line in result.stdout.splitlines()[:-1]] == ["200"] * 4 + ["401"] + ["404"] * 3
