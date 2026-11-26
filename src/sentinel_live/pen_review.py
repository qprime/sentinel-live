from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path

from sentinel_live.shop import Point

_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class PenReview:
    path: Path
    sha256: str
    tool_id: str
    tool_name: str
    mark_width_mm: float
    entry: Point
    clearance_mm: float

    def fields(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "sha256": self.sha256,
            "schema_version": _SCHEMA_VERSION,
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "mark_width_mm": self.mark_width_mm,
            "entry_xy_mm": [self.entry.x_mm, self.entry.y_mm],
            "start_z_mm": 0,
            "clearance_mm": self.clearance_mm,
            "work_coordinate_system": "G54",
            "spindle": "off",
        }


def _number(value: object, field: str) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            pass
        else:
            if isfinite(number):
                return number
    raise ValueError(f"Pen review requires a finite {field}")


def read_pen_review(
    program: Path, blueprint: Path, *, machine_profile: str, tool_id: str
) -> PenReview:
    if not program.name.endswith(".plot.nc") or blueprint != program.with_suffix(".svg"):
        raise ValueError("Pen compile requires a matching .plot.nc and .plot.svg")
    path = program.with_suffix(".json")
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing Mill UI .plot.json review record; compile the job again")
    content = path.read_bytes()
    try:
        record = json.loads(content)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid pen review JSON: {error}") from error
    if not isinstance(record, dict):
        raise ValueError("Pen review record must be an object")
    version = record.get("schema_version")
    if type(version) is not int or version != _SCHEMA_VERSION:
        raise ValueError(f"Unsupported pen review schema version: {version!r}")
    for key, expected in (
        ("tool_id", tool_id),
        ("machine_profile", machine_profile),
        ("program", program.name),
        ("preview", blueprint.name),
    ):
        if record.get(key) != expected:
            raise ValueError(f"Pen review {key} does not match the compile ({expected!r})")
    if record.get("work_coordinate_system") != "G54" or record.get("spindle") != "off":
        raise ValueError("Pen review requires G54 and spindle off")
    if _number(record.get("start_z_mm"), "start_z_mm") != 0:
        raise ValueError("Pen review requires a start at work Z zero")
    name = record.get("tool_name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Pen review requires a tool name")
    width = _number(record.get("mark_width_mm"), "mark_width_mm")
    clearance = _number(record.get("clearance_mm"), "clearance_mm")
    if width <= 0 or clearance <= 0:
        raise ValueError("Pen review requires a positive mark width and clearance")
    xy = record.get("entry_xy_mm")
    if not isinstance(xy, list) or len(xy) != 2:
        raise ValueError("Pen review requires two entry_xy_mm coordinates")
    entry = Point(_number(xy[0], "entry X"), _number(xy[1], "entry Y"))
    return PenReview(path, sha256(content).hexdigest(), tool_id, name, width, entry, clearance)
