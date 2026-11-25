from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from sentinel_live.shop import (
    Bounds,
    Observation,
    Point,
    SetupSource,
    ShopSetup,
    _bounds,
    _fixtures,
    _object,
    _point,
    _text,
    write_json,
)

_WORK_SETUP_SCHEMA = 1


@dataclass(frozen=True)
class WorkSetup:
    machine_id: str
    name: str
    origin: Point
    stock: Bounds
    fixtures: tuple[Bounds, ...] | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.machine_id)
        _validate_identifier(self.name)
        if self.stock.x_min_mm >= self.stock.x_max_mm or self.stock.y_min_mm >= self.stock.y_max_mm:
            raise ValueError("Usable stock bounds must have positive width and height")

    def shop_setup(self, current: ShopSetup, origin: Point) -> ShopSetup:
        if current.machine is None or current.machine.value.machine_id != self.machine_id:
            raise ValueError("Shop snapshot must identify the same machine as the saved setup")
        return replace(
            current,
            stock=Observation(self.stock, SetupSource.OPERATOR),
            work_zero=Observation(origin, SetupSource.CONTROLLER),
            fixtures=(
                Observation(self.fixtures, SetupSource.OPERATOR)
                if self.fixtures is not None
                else None
            ),
        )


def _validate_identifier(text: str) -> None:
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", text) is None:
        raise ValueError("Machine ID and setup name must be alphanumeric, with optional - or _")


def work_setup_root() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    state = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return state / "sentinel-live" / "setups"


@dataclass(frozen=True)
class WorkSetupKey:
    root: Path
    machine_id: str
    name: str

    def __post_init__(self) -> None:
        _validate_identifier(self.machine_id)
        _validate_identifier(self.name)

    @property
    def path(self) -> Path:
        return self.root / self.machine_id / f"{self.name}.json"

    def load(self) -> WorkSetup:
        data = _object(json.loads(self.path.read_text(encoding="utf-8")))
        if (
            type(data.get("schema_version")) is not int
            or data["schema_version"] != _WORK_SETUP_SCHEMA
        ):
            raise ValueError("Unsupported saved work setup schema")
        fixtures = data.get("fixtures")
        setup = WorkSetup(
            _text(data.get("machine_id")),
            _text(data.get("name")),
            _point(data.get("origin")),
            _bounds(data.get("stock")),
            _fixtures(fixtures) if fixtures is not None else None,
        )
        if setup.machine_id != self.machine_id or setup.name != self.name:
            raise ValueError("Saved work setup identity does not match its machine and name")
        return setup

    def save(self, setup: WorkSetup) -> None:
        if setup.machine_id != self.machine_id or setup.name != self.name:
            raise ValueError("Saved work setup identity does not match its machine and name")
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(
            path,
            json.dumps({"schema_version": _WORK_SETUP_SCHEMA, **asdict(setup)}, indent=2) + "\n",
        )
