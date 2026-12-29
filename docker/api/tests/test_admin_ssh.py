"""Настройка SSH из инструкции. Две временные домашние директории, без сети."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOC = (Path(__file__).resolve().parents[3] / "docs/admin-first-start.md").read_text()
REGISTER, ACTIVATE = re.findall(r"^```bash\n(.*?)^```$", DOC.split("## 0. ")[0], re.S | re.M)
STUB = r'''#!/bin/bash
set -eu
case "${0##*/}" in
  ssh-keygen)
    case "$1" in
      -t)
        [[ $2 == ed25519 && $6 == "$HOME/.ssh/act-ocr-vdi" ]] || exit 98
        echo created >> "$TRACE"
        echo PRIVATE_SENTINEL > "$6"
        echo 'ssh-ed25519 TEST_PUBLIC act-ocr-vdi' > "$6.pub" ;;
      -y) echo 'ssh-ed25519 TEST_PUBLIC' ;;
      -F)
        [[ $3 == -l && $4 == -E && $5 == sha256 ]] || exit 98
        [[ $CASE == known ]] || exit 1
        echo "saved-$2" ;;
      -lf) if [[ $2 == - ]]; then read -r line; [[ $line == 'ssh-ed25519 TEST_PUBLIC' ]]; fi ;;
      *) exit 98 ;;
    esac ;;
  ssh)
    [[ "$*" == *"User=test.operator"* && "$*" == *"ForwardAgent=no"* ]] || exit 98
    if [[ "$*" == *'BatchMode=no'* ]]; then
      [[ "$*" == *StrictHostKeyChecking=ask* && "$*" == *PubkeyAuthentication=no* ]] || exit 98
      [[ "$*" == *"HostKeyAlias=ocr.delta.local"* && "$*" == *"Hostname=10.77.95.68"* &&
         "$*" == *"FingerprintHash=sha256"* && "$*" == *"UpdateHostKeys=no"* ]] || exit 98
      [[ $CASE != denied && $CASE != changed ]] || exit 255
      export HOME="$VM"
      cd "$HOME"
      exec bash -c "${!#}"
    fi
    [[ "$*" == *'BatchMode=yes'* && "$*" == *'StrictHostKeyChecking=yes'* &&
       "$*" == *'IdentitiesOnly=yes'* && "$*" == *'PreferredAuthentications=publickey'* &&
       "$*" == *"-i $HOME/.ssh/act-ocr-vdi"* ]] || exit 98
    [[ $CASE != untrusted ]] || exit 255
    echo SSH_KEY_OK ;;
  ssh-agent)
    echo agent >> "$TRACE"
    echo 'export SSH_AUTH_SOCK=synthetic' ;;
  ssh-add)
    if [[ $1 == -l ]]; then exit "$AGENT_RC"; fi
    [[ $1 == -t && $2 == 3600 && $3 == "$HOME/.ssh/act-ocr-vdi" ]] || exit 98
    [[ $AGENT_RC != 2 || $SSH_AUTH_SOCK == synthetic ]] || exit 98
    echo loaded >> "$TRACE" ;;
esac
'''


@pytest.fixture
def ssh_env(tmp_path):
    home = tmp_path / "VDI User"
    vm = tmp_path / "vm"
    home.mkdir()
    vm.mkdir()
    for name in "bash awk mkdir grep".split():
        (tmp_path / name).symlink_to(shutil.which(name))
    for name in "ssh ssh-keygen ssh-add ssh-agent".split():
        stub = tmp_path / name
        stub.write_text(STUB)
        stub.chmod(0o700)
    trace = tmp_path / "trace"

    def run(block=REGISTER, user="test.operator", scenario="normal", agent_rc=2):
        result = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", block],
            env=dict(HOME=str(home), VM=str(vm), PATH=str(tmp_path), TRACE=str(trace),
                     CASE=scenario, AGENT_RC=str(agent_rc)),
            cwd=home, input=user + "\n", text=True, capture_output=True, timeout=5,
        )
        assert "PRIVATE_SENTINEL" not in result.stdout + result.stderr
        return result

    return run, home / ".ssh/act-ocr-vdi", vm / ".ssh/authorized_keys", trace


def test_registration_preserves_keys_and_is_repeatable(ssh_env):
    run, key, authorized, trace = ssh_env
    authorized.parent.mkdir()
    authorized.write_text("existing entry")
    assert "SSH_KEY_ADDED" in run().stdout
    assert "SSH_KEY_PRESENT" in run().stdout
    assert trace.read_text().splitlines() == ["created"]
    assert authorized.read_text() == "existing entry\nssh-ed25519 TEST_PUBLIC act-ocr-vdi\n"
    assert key.stat().st_mode & 0o077 == 0


def test_registration_rejects_bad_user_and_partial_pair(ssh_env):
    run, key, authorized, trace = ssh_env
    assert "SSH_USER_INVALID" in run(user="-o ProxyCommand=bad").stdout
    key.parent.mkdir()
    key.write_text("existing")
    assert "SSH_KEY_PAIR_INCOMPLETE" in run().stdout
    key.with_suffix(".pub").write_text("ssh-ed25519 OTHER act-ocr-vdi\n")
    assert "SSH_KEY_MISMATCH" in run().stdout
    assert not trace.exists() and not authorized.exists()


def test_registration_fails_closed(ssh_env):
    run, key, authorized, trace = ssh_env
    assert run(scenario="denied").returncode == 255 and not authorized.exists()
    authorized.parent.mkdir()
    authorized.symlink_to(key)
    assert run().returncode != 0
    assert key.read_text() == "PRIVATE_SENTINEL\n"


@pytest.mark.parametrize("agent_rc", [0, 1, 2])
def test_load_key_and_reuse_options(ssh_env, agent_rc):
    run, key, authorized, trace = ssh_env
    assert run().returncode == 0
    result = run(ACTIVATE + '\nprintf "%s\\n" "${ocr_ssh[@]}"', agent_rc=agent_rc)
    assert "SSH_KEY_OK" in result.stdout and "User=test.operator" in result.stdout
    assert str(key) in result.stdout
    assert trace.read_text().splitlines() == ["created"] + ["agent"] * (agent_rc == 2) + ["loaded"]
    assert "SSH_KEY_CHECK" in run(ACTIVATE, scenario="untrusted").stdout


def test_first_contact_is_manual_and_only_in_registration(ssh_env):
    run, _, authorized, _ = ssh_env
    assert "консол" not in DOC.lower() and "TOFU" in DOC
    assert DOC.count("StrictHostKeyChecking=ask") == 1
    assert not re.search(r"StrictHostKeyChecking=(?:no|off|accept-new)|ssh-keyscan|ssh-keygen -R", DOC)
    assert "StrictHostKeyChecking=yes" in ACTIVATE
    assert run(scenario="changed").returncode == 255 and not authorized.exists()
    result = run(scenario="known")
    assert result.returncode == 0
    assert "saved-ocr.delta.local" in result.stdout and "saved-10.77.95.68" in result.stdout
