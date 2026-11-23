from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

_SCHEMA_VERSION = 1
_PROFILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class MachineSelection:
    registry: Path
    machine_id: str


@dataclass(frozen=True)
class PlanningProfile:
    name: str
    sha256: str

    def verify(self, machines_dir: Path) -> None:
        file = machines_dir / "cnc" / f"{self.name}.yml"
        with file.open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        if actual != self.sha256:
            raise ValueError(f"mill_ui machine profile {self.name!r} differs from the registry")


def _table(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"Machine registry is missing {label}")
    return value


def load_planning_profile(selection: MachineSelection) -> PlanningProfile:
    with selection.registry.open("rb") as stream:
        data = tomllib.load(stream)
    version = data.get("schema_version")
    if type(version) is not int or version != _SCHEMA_VERSION:
        raise ValueError("Unsupported machine registry schema_version")
    machines = _table(data.get("machines"), "machines")
    machine = _table(machines.get(selection.machine_id), f"machine {selection.machine_id!r}")
    model = machine.get("model")
    if not isinstance(model, str) or _PROFILE_NAME.fullmatch(model) is None:
        raise ValueError(f"Invalid mill_ui model for machine {selection.machine_id!r}")
    models = _table(data.get("models"), "models")
    profile = _table(models.get(model), f"model {model!r}")
    digest = profile.get("profile_sha256")
    if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
        raise ValueError(f"Invalid profile_sha256 for model {model!r}")
    return PlanningProfile(model, digest)
