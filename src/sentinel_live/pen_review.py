from __future__ import annotations

import json
import re
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError, fromstring

from sentinel_live.shop import Point

_SCHEMA_VERSION = 1
_SVG_NS = "{http://www.w3.org/2000/svg}"
_PLOT_TRANSFORM = re.compile(r"translate\(0,([^,)]+)\) scale\(1,-1\)")


@dataclass(frozen=True)
class PenReview:
    path: Path
    sha256: str
    tool_id: str
    tool_name: str
    mark_width_mm: float
    entry: Point
    clearance_mm: float
    blueprint_sha256: str
    strokes: tuple[tuple[Point, ...], ...]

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


def _read_stroke(element: Element) -> tuple[Point, ...]:
    if element.tag != f"{_SVG_NS}polyline" or element.get("transform") is not None:
        raise ValueError("Pen SVG requires work-coordinate polylines")
    points: list[Point] = []
    for pair in element.get("points", "").split():
        x, y = pair.split(",")
        points.append(Point(float(x), float(y)))
    if len(points) < 2:
        raise ValueError("Pen SVG stroke requires at least two points")
    return tuple(points)


def _read_strokes(svg: bytes, entry: Point, mark_width_mm: float) -> tuple[tuple[Point, ...], ...]:
    try:
        root = fromstring(svg)
    except (LookupError, ParseError) as error:
        raise ValueError(f"Invalid plot SVG: {error}") from error
    groups = root.findall(f"{_SVG_NS}g")
    expected_children = {f"{_SVG_NS}{tag}" for tag in ("g", "title", "text")}
    if (
        root.tag != f"{_SVG_NS}svg"
        or len(groups) != 1
        or len(groups[0]) == 0
        or any(child.tag not in expected_children for child in root)
    ):
        raise ValueError("Pen SVG must contain a group of work-coordinate strokes")
    group = groups[0]
    # Mill UI stores G54 points in the group and flips Y for standalone SVG display.
    transform = _PLOT_TRANSFORM.fullmatch(group.get("transform", ""))
    if transform is None or not isfinite(float(transform[1])) or root.get("transform") is not None:
        raise ValueError("Pen SVG is missing the expected mill_ui work-coordinate transform")
    if float(group.get("stroke-width", "nan")) != mark_width_mm:
        raise ValueError("Pen SVG stroke width does not match the pen review")
    strokes: list[tuple[Point, ...]] = []
    for element in group:
        strokes.append(_read_stroke(element))
    if strokes[0][0] != entry:
        raise ValueError("Pen SVG start does not match the pen review")
    return tuple(strokes)


def read_pen_review(
    program: Path, blueprint: Path, *, machine_profile: str, tool_id: str
) -> PenReview:
    """Read the matching pen record and validate its entry and width against the exact SVG."""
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
    svg = blueprint.read_bytes()
    strokes = _read_strokes(svg, entry, width)
    return PenReview(
        path,
        sha256(content).hexdigest(),
        tool_id,
        name,
        width,
        entry,
        clearance,
        sha256(svg).hexdigest(),
        strokes,
    )
