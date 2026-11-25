from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Generic, TypeVar

from sentinel_live.modes import PartMode


class SetupSource(StrEnum):
    OPERATOR = "operator"
    CONTROLLER = "controller"
    CONFIGURATION = "configuration"


@dataclass(frozen=True)
class Point:
    x_mm: float
    y_mm: float

    def __post_init__(self) -> None:
        if not isfinite(self.x_mm) or not isfinite(self.y_mm):
            raise ValueError("Work zero coordinates must be finite")


@dataclass(frozen=True)
class Bounds:
    x_min_mm: float
    y_min_mm: float
    x_max_mm: float
    y_max_mm: float

    def __post_init__(self) -> None:
        if not all(
            isfinite(value)
            for value in (self.x_min_mm, self.y_min_mm, self.x_max_mm, self.y_max_mm)
        ):
            raise ValueError("XY bounds must be finite")
        if self.x_min_mm > self.x_max_mm or self.y_min_mm > self.y_max_mm:
            raise ValueError("XY bounds must have minimum coordinates at or below the maximum")

    def contains(self, other: Bounds) -> bool:
        return (
            self.x_min_mm <= other.x_min_mm <= other.x_max_mm <= self.x_max_mm
            and self.y_min_mm <= other.y_min_mm <= other.y_max_mm <= self.y_max_mm
        )

    def intersects(self, other: Bounds) -> bool:
        return (
            self.x_min_mm <= other.x_max_mm
            and other.x_min_mm <= self.x_max_mm
            and self.y_min_mm <= other.y_max_mm
            and other.y_min_mm <= self.y_max_mm
        )

    def translate(self, offset: Point) -> Bounds:
        return Bounds(
            self.x_min_mm + offset.x_mm,
            self.y_min_mm + offset.y_mm,
            self.x_max_mm + offset.x_mm,
            self.y_max_mm + offset.y_mm,
        )


@dataclass(frozen=True)
class Machine:
    machine_id: str
    bounds: Bounds

    def __post_init__(self) -> None:
        if not self.machine_id:
            raise ValueError("Machine ID must be nonempty")


@dataclass(frozen=True)
class Tool:
    tool_id: str
    mode: PartMode

    def __post_init__(self) -> None:
        if not self.tool_id:
            raise ValueError("Tool ID must be nonempty")


T = TypeVar("T", covariant=True)


@dataclass(frozen=True)
class Observation(Generic[T]):
    value: T
    source: SetupSource
    stale: bool = False


@dataclass(frozen=True)
class ShopSetup:
    machine: Observation[Machine] | None = None
    stock: Observation[Bounds] | None = None
    tool: Observation[Tool] | None = None
    work_zero: Observation[Point] | None = None
    fixtures: Observation[tuple[Bounds, ...]] | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2) + "\n"


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("Expected a shop setup record")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Expected nonempty text in shop setup")
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError("Expected a numeric millimeter coordinate")
    try:
        return float(value)
    except OverflowError as error:
        raise ValueError("Millimeter coordinate is out of range") from error


def _bounds(value: object) -> Bounds:
    item = _object(value)
    return Bounds(
        _number(item.get("x_min_mm")),
        _number(item.get("y_min_mm")),
        _number(item.get("x_max_mm")),
        _number(item.get("y_max_mm")),
    )


def _machine(value: object) -> Machine:
    item = _object(value)
    return Machine(_text(item.get("machine_id")), _bounds(item.get("bounds")))


def _tool(value: object) -> Tool:
    item = _object(value)
    return Tool(_text(item.get("tool_id")), PartMode(_text(item.get("mode"))))


def _point(value: object) -> Point:
    item = _object(value)
    return Point(_number(item.get("x_mm")), _number(item.get("y_mm")))


def _fixtures(value: object) -> tuple[Bounds, ...]:
    if not isinstance(value, list):
        raise ValueError("Fixture observations must contain a list of bounds")
    return tuple(_bounds(item) for item in value)


def _observation(value: object, parse: Callable[[object], T]) -> Observation[T] | None:
    if value is None:
        return None
    item = _object(value)
    source = SetupSource(_text(item.get("source")))
    stale = item.get("stale", False)
    if not isinstance(stale, bool):
        raise ValueError("Observation stale flag must be a boolean")
    return Observation(parse(item.get("value")), source, stale)


def read_setup(path: Path) -> ShopSetup:
    data = _object(json.loads(path.read_text(encoding="utf-8")))
    return ShopSetup(
        _observation(data.get("machine"), _machine),
        _observation(data.get("stock"), _bounds),
        _observation(data.get("tool"), _tool),
        _observation(data.get("work_zero"), _point),
        _observation(data.get("fixtures"), _fixtures),
    )


def write_setup(path: Path, setup: ShopSetup) -> None:
    write_json(path, setup.to_json())


def write_json(path: Path, content: str) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
