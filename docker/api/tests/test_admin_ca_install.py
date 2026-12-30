"""Обследование 0.8 и установка УЦ в 5.А. Только локальные имитаторы и временная файловая система."""
import base64
import hashlib
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()


def block(section):
    text = re.split(r"^#{2,3} ", DOC.split(f"## {section}. ", 1)[1], maxsplit=1, flags=re.M)[0]
    code, = re.findall(r"^```bash\n(.*?)^```$", text, re.S | re.M)
    return code


TEMPLATES = block("0.8")
INSTALL = block("5.А")


def test_stage_zero_stops_before_changes():
    stage = DOC.split("## 0. ", 1)[1].split("## 1. ", 1)[0]
    assert re.findall(r"^## (0\.\d+)\. ", stage, re.M) == [f"0.{i}" for i in range(1, 9)]
    commands = "\n".join(re.findall(r"^```bash\n(.*?)^```$", stage, re.S | re.M))
    assert "0.9" not in DOC
    assert "BEGIN_OCR_TEMPLATES" in commands
    assert "BEGIN_GATEWAY_CA_INSTALL" not in commands
    assert not re.search(r"\b(install|mkdir|touch|rm|tee|chmod|chown|NamedTemporaryFile|"
                         r"unlink|fchmod|write_bytes|write_text|Import-Certificate|certreq(?!\.exe powershell\.exe))\b", commands, re.I)
    assert not re.search(r"sudo\s+-(?:v|k|K)\b", commands)
    assert "sudo -N -- /bin/bash --noprofile --norc -s <<'READ_ONLY'" in commands
    assert "sudo -n " not in commands
    assert not re.search(r"\bdocker (?:run|up|start|restart|pull|load(?! --help))\b", commands)


def test_step_five_checks_ca_before_key():
    prefix, step = DOC.split("## 5. ", 1)
    step = step.split("## 6. ", 1)[0]
    assert DOC.count("BEGIN_GATEWAY_CA_INSTALL") == 1
    assert "BEGIN_GATEWAY_CA_INSTALL" not in prefix
    _, prepare = step.split("### 5.А. ", 1)
    prepare, connect = prepare.split("### 5.Б. ", 1)
    assert INSTALL in prepare and "FILE=HTTP_401" in prepare and "SSH_EXIT=0" in prepare
    assert "повторите 0.5" in prepare and "LLM_GATEWAY_API_KEY" not in prepare
    assert connect.index("sudo install") < connect.index('test "$code" = 401') < connect.index("getpass.getpass")


STUB = r'''#!/bin/bash
case "${0##*/}" in
  powershell.exe)
    [[ $MSYS2_ARG_CONV_EXCL == '*' && $* == *'-NoProfile -NonInteractive -Command'* ]] || exit 99
    echo PRIVATE >&2
    case "$CASE" in
      timeout) exit 124 ;;
      ambiguous) echo AMBIGUOUS ;;
      absent) echo NO_MATCH ;;
      directory) echo DIRECTORY=UNKNOWN ;;
      templates)
        echo PRIVATE
        echo 'PUBLISHED=8 PRIVATE'
        printf 'DIRECTORY=OK\r\nPUBLISHED=8\r\nSERVER_AUTH=4\r\nCSR_CANDIDATES=2\r\nUNRESOLVED=4\r\n' ;;
      *) cat input ;;
    esac ;;
  ssh)
    echo ssh >> calls
    [[ $* == *HostKeyAlias=ocr.delta.local* && $* == *Hostname=10.77.95.68* &&
       $* == *StrictHostKeyChecking=yes* && $* == *UpdateHostKeys=no* &&
       $* == *BatchMode=yes* && $* == *User=test.private* && $* == *ForwardAgent=no* &&
       $* == *ClearAllForwardings=yes* && -z $public_ca && -z $data ]] || exit 99
    IFS=: read -r hash payload < input
    [[ $* != *"${payload:0:24}"* ]] || exit 99
    if [[ $CASE == offline ]]; then exit 255; fi
    if [[ $1 == -tt ]]; then
      if [[ $CASE == tamper ]]; then printf 0 >> stage/act-ca-*; fi
      if [[ $CASE == disconnect ]]; then exit 255; fi
    fi
    exec /bin/bash --noprofile --norc -c "${!#}" ;;
  sudo)
    echo sudo >> calls
    [[ $1 == /usr/bin/python3 && $2 == -IBS && $3 == -c ]] || exit 99
    if [[ $CASE == denied ]]; then exit 1; fi
    shift
    exec python3 "$@" ;;
esac
'''
MOCK_TLS = '''
    class Connection:
        def request(self, method, path):
            assert (method, path) == ("GET", "/v1/models")
            if os.environ["CASE"] == "tls":
                raise ssl.SSLError()
        def getresponse(self):
            self.status = 200 if os.environ["CASE"] == "open" else 401
            return self
        def close(self):
            pass
    conn = Connection()
'''


def prepare(tmp_path):
    for name in ("cat", "timeout", "awk", "rm"):
        (tmp_path / name).symlink_to(shutil.which(name))
    (tmp_path / "python3").symlink_to(sys.executable)
    for name in ("powershell.exe", "ssh", "sudo"):
        stub = tmp_path / name
        stub.write_text(STUB)
        stub.chmod(0o700)


def run(tmp_path, code, scenario):
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-eua", "-c", "ocr_ssh=(-o User=test.private)\n" + code],
        cwd=tmp_path, env=dict(PATH=str(tmp_path), CASE=scenario), stdin=subprocess.DEVNULL,
        text=True, capture_output=True, check=True, timeout=10,
    )
    out = result.stdout + result.stderr
    assert "PRIVATE" not in out and "CERTIFICATE" not in out and "Traceback" not in out
    return out


@pytest.mark.parametrize("scenario,expected", [
    ("templates", ["DIRECTORY=OK", "PUBLISHED=8", "SERVER_AUTH=4", "CSR_CANDIDATES=2",
                   "UNRESOLVED=4", "PROBE_EXIT=0"]),
    ("directory", ["DIRECTORY=UNKNOWN", "PROBE_EXIT=0"]), ("timeout", ["PROBE_EXIT=124"]),
])
def test_templates(tmp_path, scenario, expected):
    prepare(tmp_path)
    assert not re.search(r"(?i)\b(certreq|sudo|ssh|set-adobject|submit|git|curl|out-file|set-content)\b", TEMPLATES)
    for part in ("certificateTemplates", "pKICertificateTemplate", "pKIExtendedKeyUsage",
                 "msPKI-Certificate-Application-Policy", "msPKI-Certificate-Name-Flag",
                 "1.3.6.1.5.5.7.3.1", "-band 1", "$pending.ContainsKey"):
        assert part in TEMPLATES
    assert run(tmp_path, TEMPLATES, scenario).splitlines() == ["BEGIN_OCR_TEMPLATES", *expected, "END_OCR_TEMPLATES"]
    assert not (tmp_path / "calls").exists()


@pytest.fixture(scope="module")
def der(tmp_path_factory):
    return subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-keyout", os.devnull, "-outform", "DER", "-subj", "/CN=synthetic.invalid",
         "-addext", "basicConstraints=critical,CA:TRUE"],
        cwd=tmp_path_factory.mktemp("synthetic"), capture_output=True, check=True,
    ).stdout


def local_install(code):
    assert "CERT_NONE" not in code and "Authorization" not in code and "sudo -S" not in code
    assert 'ctx.hostname_checks_common_name = False' in code and 'ssl.create_default_context(cafile=' in code
    assert code.count("/srv/act-pki") == 2 and code.count("/tmp") == 2
    return (code.replace("/srv/act-pki", "srv/act-pki").replace("/tmp", "stage")
            .replace("print(f.name)", "print(os.path.relpath(f.name))")
            .replace("s.st_uid != 0", "s.st_uid != os.getuid()"))


@pytest.mark.parametrize("scenario,expected", [
    ("ok", "CA_FILE=CREATED"), ("conflict", "CA_FILE=CONFLICT"), ("symlink", "CA_FILE=UNSAFE"),
    ("unsafe", "CA_FILE=UNSAFE"), ("dirlink", "CA_FILE=UNSAFE"), ("tamper", "SHA256=MISMATCH"),
    ("ambiguous", "ROOT=AMBIGUOUS"), ("absent", "ROOT=NO_MATCH"), ("timeout", "ROOT=UNAVAILABLE"),
    ("bad_hash", "SHA256=MISMATCH"), ("open", "GATEWAY=CHECK"), ("tls", "GATEWAY_OR_FILE=CHECK"),
    ("offline", "BEFORE=FAILED"), ("denied", "INSTALL=CHECK"), ("disconnect", "INSTALL=CHECK"),
    ("noise", "ROOT=INVALID"),
])
def test_ca_install(tmp_path, der, scenario, expected):
    prepare(tmp_path)
    (tmp_path / "stage").mkdir()
    (tmp_path / "srv").mkdir(mode=0o755)
    digest = hashlib.sha256(der).hexdigest().upper() if scenario != "bad_hash" else "0" * 64
    payload = base64.b64encode(der).decode()
    data = f"{digest}:{payload}\r\n"
    (tmp_path / "input").write_text(data + ("PRIVATE\n" if scenario == "noise" else ""))
    dest = tmp_path / "srv/act-pki/ca.pem"
    if scenario == "dirlink":
        dest.parent.symlink_to(tmp_path / "srv", target_is_directory=True)
    elif scenario in ("conflict", "symlink", "unsafe"):
        dest.parent.mkdir(mode=0o755)
        if scenario == "symlink":
            dest.symlink_to("missing")
        elif scenario == "unsafe":
            dest.parent.chmod(0o777)
        else:
            dest.write_text("unchanged")
            dest.chmod(0o644)
    code = local_install(INSTALL)
    target = '    conn = http.client.HTTPSConnection("llmgate.delta.local", 8443, context=ctx, timeout=7)'
    assert code.count(target) == 1
    code = code.replace(target, MOCK_TLS)
    out = run(tmp_path, code, scenario)
    assert expected in out and digest not in out and payload not in out
    assert "END_GATEWAY_CA_INSTALL" in out and not list((tmp_path / "stage").iterdir())
    if scenario == "ok":
        assert "SHA256=OK\nFILE=HTTP_401\nSSH_EXIT=0" in out
        assert ssl.PEM_cert_to_DER_cert(dest.read_text()) == der
        assert dest.stat().st_mode & 0o777 == 0o644 and dest.parent.stat().st_mode & 0o777 == 0o711
        inode = dest.stat().st_ino
        repeat = run(tmp_path, code, scenario)
        assert "CA_FILE=PRESENT" in repeat and "FILE=HTTP_401" in repeat
        assert dest.stat().st_ino == inode and list(dest.parent.iterdir()) == [dest]
    else:
        assert "FILE=HTTP_401" not in out and "CA_FILE=CREATED" not in out
        if scenario == "conflict":
            assert dest.read_text() == "unchanged"
        else:
            assert not dest.exists()
        if scenario == "symlink":
            assert dest.is_symlink()
        if scenario in ("bad_hash", "open", "tls", "ambiguous", "noise", "absent", "timeout"):
            assert not dest.parent.exists()
            assert not (tmp_path / "calls").exists() or "sudo" not in (tmp_path / "calls").read_text()
