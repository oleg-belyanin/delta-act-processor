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


CHAIN, ENROLL = block("0.6"), block("0.7")
PROBE = CHAIN.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
CA_STUB = r'''#!/bin/bash
echo PRIVATE >&2
case "${0##*/}" in
  powershell.exe)
    [[ $MSYS2_ARG_CONV_EXCL == '*' && $* == *'-NoProfile -NonInteractive -Command'* ]] || exit 99
    case "$CASE" in
      timeout) exit 124 ;;
      failed) exit 1 ;;
    esac
    if [[ $* == *'LocalMachine\Root'* ]]; then
      case "$CASE" in
        none) echo NO_MATCH ;;
        multiple) echo AMBIGUOUS ;;
        noisy) printf 'PRIVATE\nMIFIXTURE\n' ;;
        *) printf 'MIFIXTURE\r\n' ;;
      esac
    else
      [[ $* == *'-ping 8'* && $* == *'-CATemplates'* ]] || exit 99
      echo PRIVATE
      echo 'DIRECTORY=OK PRIVATE'
      case "$CASE" in
        unknown) echo 'DIRECTORY=UNKNOWN' ;;
        denied) printf 'DIRECTORY=OK\nWEB_SERVER=NOT_LISTED\nCA_PING=CHECK\nCA_TEMPLATES=UNKNOWN\n' ;;
        *) printf 'DIRECTORY=OK\r\nWEB_SERVER=PUBLISHED\r\nCA_PING=OK\r\nCA_TEMPLATES=OK\r\n' ;;
      esac
    fi ;;
  ssh)
    echo called >> trace
    [[ $* == *StrictHostKeyChecking=yes* && $* == *BatchMode=yes* && $* == *ForwardAgent=no* &&
       $* == *UpdateHostKeys=no* && $* == *ClearAllForwardings=yes* && $* == *Hostname=10.77.95.68* &&
       $* == *HostKeyAlias=ocr.delta.local* && $* == *User=test.private* && $* != *MIFIXTURE* ]] || exit 99
    [[ -z $cert ]] || exit 99
    # Проверяем кавычки удалённой shell и передачу только через stdin.
    exec /bin/bash -c "${!#}" ;;
  python3)
    [[ $1 == -IBS && $2 == -c && $# == 3 && $3 == *'print("CORP_CA=" + check())'* ]] || exit 99
    read -r data
    [[ $data == MIFIXTURE ]] || exit 99
    printf 'PRIVATE\nCORP_CA=HTTP_401 PRIVATE\nISSUER_CN=MATCH\r\nCORP_CA=HTTP_401\r\n'
    if [[ $CASE == offline ]]; then exit 255; fi ;;
esac
'''


def run_ca_block(tmp_path, code, scenario):
    for name in ("timeout", "awk", "cat"):
        if name != "timeout" or scenario != "timer":
            (tmp_path / name).symlink_to(shutil.which(name))
    for name in ("powershell.exe", "ssh", "python3"):
        stub = tmp_path / name
        stub.write_text(CA_STUB)
        stub.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eua", "-c", "ocr_ssh=(-o User=test.private)\n" + code],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), CASE=scenario), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=True, timeout=6,
    )
    assert not result.stderr
    assert (tmp_path / "trace").exists() == (code == CHAIN and scenario in ("ok", "offline"))
    return result.stdout.splitlines()


@pytest.mark.parametrize("scenario,expected", [
    ("ok", ["ROOT=UNIQUE", "ISSUER_CN=MATCH", "CORP_CA=HTTP_401", "SSH_EXIT=0"]),
    ("none", ["ROOT=NO_MATCH"]), ("multiple", ["ROOT=AMBIGUOUS"]),
    ("offline", ["ROOT=UNIQUE", "SSH_EXIT=255"]), ("noisy", ["ROOT=UNAVAILABLE"]),
    ("timer", ["ROOT=NO_TIMER"]), ("failed", ["ROOT=UNAVAILABLE"]), ("timeout", ["ROOT=TIMEOUT"]),
])
def test_ca_chain_summary(tmp_path, scenario, expected):
    assert run_ca_block(tmp_path, CHAIN, scenario) == ["BEGIN_GATEWAY_CA", *expected, "END_GATEWAY_CA"]


@pytest.mark.parametrize("scenario,expected", [
    ("ok", ["DIRECTORY=OK", "WEB_SERVER=PUBLISHED", "CA_PING=OK", "CA_TEMPLATES=OK", "PROBE_EXIT=0"]),
    ("denied", ["DIRECTORY=OK", "WEB_SERVER=NOT_LISTED", "CA_PING=CHECK", "CA_TEMPLATES=UNKNOWN", "PROBE_EXIT=0"]),
    ("unknown", ["DIRECTORY=UNKNOWN", "PROBE_EXIT=0"]), ("timer", ["DIRECTORY=NO_TIMER"]),
    ("timeout", ["PROBE_EXIT=124"]), ("failed", ["PROBE_EXIT=1"]),
])
def test_enrollment_summary(tmp_path, scenario, expected):
    assert run_ca_block(tmp_path, ENROLL, scenario) == ["BEGIN_OCR_ENROLLMENT", *expected, "END_OCR_ENROLLMENT"]


def test_ca_read_only():
    for code in (CHAIN, ENROLL):
        assert not re.search(r"(?i)\b(certreq|sudo|import-certificate|export-certificate|set-catemplates|"
                             r"addstore|submit|curl|git|scp|tee|clip|authorization|set-content|out-file)\b", code)
    assert "CurrentUser" not in CHAIN and "CERT_NONE" not in CHAIN
    assert "trust_env" not in CHAIN and "http://" not in CHAIN
    assert "certutil.exe -config $target -ping" in ENROLL
    assert "certutil.exe -config $target -CATemplates" in ENROLL


@pytest.mark.parametrize("issuer,expected", [
    ("delta-AUS-CA", "MATCH"), ("Synthetic intermediate", "OTHER"), (None, "UNKNOWN"),
])
def test_corporate_ca_probe(issuer, expected, capsys):
    import io

    with patch("sys.stdin", buffer=io.BytesIO(b"dGVzdA==\n")), patch("ssl.create_default_context") as ctx, \
            patch.object(http.client, "HTTPSConnection") as https:
        conn = https.return_value
        conn.sock.getpeercert.return_value = {"issuer": ((("commonName", issuer),),)} if issuer else {}
        conn.getresponse.return_value.status = 401
        exec(PROBE, {})
        ctx.assert_called_once_with(cadata=b"test")
        assert ctx.return_value.hostname_checks_common_name is False
        https.assert_called_once_with("llmgate.delta.local", 8443, context=ctx.return_value, timeout=7)
        conn.request.assert_called_once_with("GET", "/v1/models")
        assert capsys.readouterr().out.splitlines() == ["ISSUER_CN=" + expected, "CORP_CA=HTTP_401"]


@pytest.mark.parametrize("error,expected", [
    (ssl.SSLCertVerificationError(), "VERIFY_19"), (ssl.SSLError(), "TLS_ERROR"),
    (TimeoutError(), "TIMEOUT"), (OSError(), "CONNECT_ERROR"),
])
def test_corporate_ca_failure(error, expected, capsys):
    import io

    if isinstance(error, ssl.SSLCertVerificationError):
        error.verify_code = 19
    with patch("sys.stdin", buffer=io.BytesIO(b"dGVzdA==\n")), patch("ssl.create_default_context"), \
            patch.object(http.client, "HTTPSConnection") as https:
        https.return_value.connect.side_effect = error
        exec(PROBE, {})
        https.return_value.request.assert_not_called()
        assert capsys.readouterr().out.strip() == "CORP_CA=" + expected
