from __future__ import annotations

import json
import logging
import subprocess
from base64 import b64encode
from dataclasses import dataclass
from pathlib import PurePosixPath
from shlex import join

from sentinel_live.approval import ReviewedPart

logger = logging.getLogger(__name__)

# Runs on the Sender host under the same account as the private Sender socket.
# This helper only verifies and stages the transferred files.
_RECEIVE = """
import base64
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

os.umask(0o077)
payload = json.load(sys.stdin)
review = payload["review"]
canonical = json.dumps(review, sort_keys=True, separators=(",", ":")).encode()
approval = hashlib.sha256(canonical).hexdigest()
if approval != payload["approval_id"]:
    raise SystemExit("Transferred review does not match the approval ID")

program = base64.b64decode(payload["program"], validate=True)
blueprint = base64.b64decode(payload["blueprint"], validate=True)
files = (
    ("program.nc", program, review["program_sha256"]),
    ("blueprint.svg", blueprint, review["blueprint_sha256"]),
    ("review.json", canonical, approval),
)
for name, data, digest in files:
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"Transferred {name} does not match the approved digest")

configured_root = sys.argv[1]
root = (
    Path(configured_root) if configured_root
    else Path.home() / ".local/state/sentinel-live/staged"
).resolve()
root.mkdir(parents=True, exist_ok=True, mode=0o700)

def require_private_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SystemExit(f"Expected an account-owned private staging directory: {path}")

require_private_directory(root)
target = root / approval
if not target.exists():
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=root) as workspace:
        directory = Path(workspace)
        for name, data, _digest in files:
            path = directory / name
            path.write_bytes(data)
            path.chmod(0o400)
        try:
            # A concurrent receiver can only install a nonempty directory here.
            directory.rename(target)
        except OSError:
            if not target.exists():
                raise

require_private_directory(target)
for name, _data, digest in files:
    path = target / name
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"Staged {name} must be a regular file")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise SystemExit(f"Staged {name} does not match the approved digest")
print(str(target / "program.nc"))
"""

_CONNECT_TIMEOUT_SECONDS = 5
_TRANSFER_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class SshSender:
    host: str
    jobs_root: PurePosixPath | None = None

    def __post_init__(self) -> None:
        if not self.host or self.host != self.host.strip() or self.host.startswith("-"):
            raise ValueError("An SSH host or OpenSSH alias is required")
        if self.jobs_root is not None and not self.jobs_root.is_absolute():
            raise ValueError("The Sender host's staging directory must be absolute")

    def command(self, arguments: list[str]) -> list[str]:
        return [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "UpdateHostKeys=no",
            "-o",
            f"ConnectTimeout={_CONNECT_TIMEOUT_SECONDS}",
            "-o",
            "ClearAllForwardings=yes",
            "--",
            self.host,
            join(arguments),
        ]

    def stage(self, review: ReviewedPart, program: bytes, blueprint: bytes) -> PurePosixPath:
        payload = json.dumps(
            {
                "approval_id": review.approval_id,
                "review": review.fields(),
                "program": b64encode(program).decode("ascii"),
                "blueprint": b64encode(blueprint).decode("ascii"),
            }
        )
        root = str(self.jobs_root) if self.jobs_root is not None else ""
        try:
            result = subprocess.run(
                self.command(["python3", "-I", "-B", "-c", _RECEIVE, root]),
                input=payload,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                timeout=_TRANSFER_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"Could not stage approved files on {self.host}: {error}") from error
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit {result.returncode}"
            raise ValueError(f"Could not stage approved files on {self.host}: {detail}")
        if result.stderr.strip():
            logger.warning("%s", result.stderr.rstrip())
        path = PurePosixPath(result.stdout.strip())
        if (
            len(result.stdout.splitlines()) != 1
            or not path.is_absolute()
            or path.name != "program.nc"
            or path.parent.name != review.approval_id
        ):
            raise ValueError("Sender host did not return the approved program's staged path")
        return path
