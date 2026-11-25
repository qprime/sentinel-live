from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

import pytest

from sentinel_live.ssh_sender import SshSender

SSH_HOST = "live-sender-integration"
_WRAPPER = """
import os
import shlex
import subprocess
import sys

ssh, config, *arguments = sys.argv[1:]
command = shlex.split(arguments[-1])
client = [ssh, "-F", config, *arguments]
if os.environ.get("SENTINEL_TEST_LOSE_RUN_REPLY") and command[4:5] == ["run"]:
    accepted = subprocess.run(client, stdout=subprocess.DEVNULL, check=False)
    sys.exit(255 if accepted.returncode == 0 else accepted.returncode)
os.execv(ssh, client)
"""


@contextmanager
def loopback_ssh(directory: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Start an OpenSSH server for this test with temporary keys and a loopback port."""
    sshd = os.environ.get("SENTINEL_TEST_SSHD")
    if sshd is None:
        pytest.skip("Set SENTINEL_TEST_SSHD to run the OpenSSH integration")
    ssh = shutil.which("ssh")
    assert ssh is not None
    directory.mkdir(mode=0o700)
    host_key, identity = directory / "host", directory / "identity"
    for key in (host_key, identity):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    server_config = directory / "sshd_config"
    server_config.write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {host_key}\n"
        f"PidFile {directory / 'sshd.pid'}\nAuthorizedKeysFile {identity}.pub\n"
        "PasswordAuthentication no\nKbdInteractiveAuthentication no\n"
        "UsePAM no\nStrictModes no\n",
        encoding="utf-8",
    )
    known_hosts = directory / "known_hosts"
    public_key = (directory / "host.pub").read_text(encoding="utf-8").split()[:2]
    known_hosts.write_text(f"[127.0.0.1]:{port} {' '.join(public_key)}\n", encoding="utf-8")
    client_config = directory / "ssh_config"
    client_config.write_text(
        f"Host {SSH_HOST}\n  HostName 127.0.0.1\n  Port {port}\n"
        f"  IdentityFile {identity}\n  UserKnownHostsFile {known_hosts}\n"
        "  IdentitiesOnly yes\n  GlobalKnownHostsFile /dev/null\n",
        encoding="utf-8",
    )
    wrapper = directory / "ssh"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        f"import sys\nsys.argv[1:1] = [{ssh!r}, {str(client_config)!r}]\n" + _WRAPPER,
        encoding="utf-8",
    )
    wrapper.chmod(0o700)

    with (
        monkeypatch.context() as patch,
        (directory / "sshd.log").open("wb") as log,
        subprocess.Popen([sshd, "-D", "-e", "-f", server_config], stdout=log, stderr=log) as server,
    ):
        patch.setenv("PATH", str(directory) + os.pathsep + os.environ["PATH"])
        try:
            command = SshSender(SSH_HOST).command(["true"])
            deadline = monotonic() + 5
            while monotonic() < deadline and server.poll() is None:
                check = subprocess.run(command, capture_output=True, check=False, timeout=5)
                if check.returncode == 0:
                    break
                sleep(0.05)
            else:
                pytest.fail((directory / "sshd.log").read_text(encoding="utf-8"))
            yield SSH_HOST
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=5)
