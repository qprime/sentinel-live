from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from sentinel_live.shop import Bounds, _number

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


def _load_selection(
    selection: MachineSelection,
) -> tuple[PlanningProfile, Mapping[str, object], Mapping[str, object]]:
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
    return PlanningProfile(model, digest), machine, profile


def load_planning_profile(selection: MachineSelection) -> PlanningProfile:
    profile, _, _ = _load_selection(selection)
    return profile


@dataclass(frozen=True)
class PreviewTravel:
    bounds: Bounds
    from_profile: bool


def load_preview_travel(selection: MachineSelection, compiled: PlanningProfile) -> PreviewTravel:
    profile, machine, model = _load_selection(selection)
    if profile != compiled:
        raise ValueError("Machine selection changed since compilation")
    sender = machine.get("sender")
    installed = isinstance(sender, dict) and sender.get("generated_motion_bounds_verified") is True
    if installed:
        sender_settings = _table(sender, "Sender settings")
        bounds = _table(sender_settings.get("generated_motion_bounds_mm"), "verified motion bounds")
    else:
        planning = _table(model.get("mill_ui"), "mill_ui planning configuration")
        bounds = _table(planning.get("envelope"), "configured XY travel bounds")
    return PreviewTravel(
        Bounds(
            _number(bounds.get("x_min")),
            _number(bounds.get("y_min")),
            _number(bounds.get("x_max")),
            _number(bounds.get("y_max")),
        ),
        from_profile=not installed,
    )
