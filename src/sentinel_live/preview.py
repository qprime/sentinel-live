from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from math import ceil, floor, isfinite, log10
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypeVar
from xml.etree.ElementTree import Element, ParseError, parse

from PIL import Image, ImageDraw, ImageFont

from sentinel_live.shop import Bounds, Machine, Observation, Point, SetupSource, ShopSetup

_SIZE = (1920, 1080)
_MARGIN = 56
_DRAWING_SIDE = 112
_DRAWING_TOP = 132
_DRAWING_BOTTOM = 990
_MIN_GRID_SPACING_PX = 92
_AXIS_LENGTH_PX = 64
_NS = "{http://www.w3.org/2000/svg}"
_PLOT_TRANSFORM = re.compile(r"translate\(0,([^,)]+)\) scale\(1,-1\)")
TRAVEL_LABEL = "Machine XY envelope"
PROFILE_TRAVEL_LABEL = "Configured XY travel"

_BACKGROUND = "#121e2a"
_TRAVEL = "#263b4e"
_TRAVEL_EDGE = "#91abc0"
_STOCK = "#f5f0e4"
_STOCK_EDGE = "#d4b880"
_GRID = "#c4c0b6"
_TICK = "#434749"
_ORIGIN = "#b44520"
_CONTOUR = "#075985"
_TEXT = "#f2f6fa"

T = TypeVar("T")


def _required(observation: Observation[T] | None, label: str) -> Observation[T]:
    if observation is None:
        raise ValueError(f"Record {label} for the preview")
    if observation.stale:
        raise ValueError(f"Reconfirm {label} for the preview")
    return observation


@dataclass(frozen=True)
class PreviewSetup:
    machine: Machine
    stock: Bounds
    origin: Point
    travel_label: str

    def __post_init__(self) -> None:
        for bounds, label in (
            (self.machine.bounds, "Machine envelope"),
            (self.stock, "Usable material"),
        ):
            if bounds.x_min_mm == bounds.x_max_mm or bounds.y_min_mm == bounds.y_max_mm:
                raise ValueError(f"{label} needs positive XY dimensions for the preview")

    @classmethod
    def from_shop(cls, snapshot: ShopSetup, machine_id: str) -> PreviewSetup:
        machine = _required(snapshot.machine, "the machine XY envelope")
        if machine.value.machine_id != machine_id:
            raise ValueError(f"Shop setup must identify the compiled machine {machine_id!r}")
        stock = _required(snapshot.stock, "usable material bounds")
        origin = _required(snapshot.work_zero, "the work origin")
        label = (
            PROFILE_TRAVEL_LABEL if machine.source is SetupSource.CONFIGURATION else TRAVEL_LABEL
        )
        return cls(machine.value, stock.value, origin.value, label)

    @property
    def travel(self) -> Bounds:
        return self.machine.bounds.translate(Point(-self.origin.x_mm, -self.origin.y_mm))


@dataclass(frozen=True)
class _Contour:
    points: tuple[Point, ...]
    stroke_mm: float
    radius_mm: float | None = None

    @property
    def bounds(self) -> Bounds:
        if self.radius_mm is not None:
            center = self.points[0]
            return Bounds(
                center.x_mm - self.radius_mm,
                center.y_mm - self.radius_mm,
                center.x_mm + self.radius_mm,
                center.y_mm + self.radius_mm,
            )
        return Bounds(
            min(point.x_mm for point in self.points),
            min(point.y_mm for point in self.points),
            max(point.x_mm for point in self.points),
            max(point.y_mm for point in self.points),
        )


def _positive(element: Element, attribute: str) -> float:
    value = float(element.get(attribute, "nan"))
    if not isfinite(value) or value <= 0:
        raise ValueError(f"Plot SVG requires a positive {attribute}")
    return value


def _read_contour(blueprint: Path) -> _Contour:
    try:
        root = parse(blueprint).getroot()
    except ParseError as error:
        raise ValueError(f"Invalid plot SVG: {error}") from error
    groups = root.findall(f"{_NS}g")
    expected_children = {f"{_NS}{tag}" for tag in ("g", "title", "text")}
    if (
        root.tag != f"{_NS}svg"
        or len(groups) != 1
        or len(groups[0]) != 1
        or any(child.tag not in expected_children for child in root)
    ):
        raise ValueError("Plot SVG must contain one work-coordinate outline")
    group = groups[0]
    # mill_ui stores G54 points in the group and flips Y for standalone SVG display.
    transform = _PLOT_TRANSFORM.fullmatch(group.get("transform", ""))
    if transform is None or not isfinite(float(transform[1])) or root.get("transform") is not None:
        raise ValueError("Plot SVG is missing the expected mill_ui work-coordinate transform")
    shape = group[0]
    if shape.get("transform") is not None:
        raise ValueError("Plot SVG outline uses an unsupported local transform")
    stroke = _positive(group, "stroke-width")
    if shape.tag == f"{_NS}circle":
        center = Point(float(shape.get("cx", "nan")), float(shape.get("cy", "nan")))
        return _Contour((center,), stroke, _positive(shape, "r"))
    if shape.tag == f"{_NS}polygon":
        points: list[Point] = []
        for pair in shape.get("points", "").split():
            x, y = pair.split(",")
            points.append(Point(float(x), float(y)))
        if len(points) >= 3:
            return _Contour(tuple(points), stroke)
    raise ValueError("Plot SVG requires a circle or a polygon with at least three points")


@dataclass(frozen=True)
class _View:
    left: float
    top: float
    x_min: float
    y_max: float
    pixels_per_mm: float

    @classmethod
    def fit(cls, bounds: Bounds) -> _View:
        width = bounds.x_max_mm - bounds.x_min_mm
        height = bounds.y_max_mm - bounds.y_min_mm
        available_width = _SIZE[0] - 2 * _DRAWING_SIDE
        available_height = _DRAWING_BOTTOM - _DRAWING_TOP
        scale = min(available_width / width, available_height / height)
        if not isfinite(scale) or scale <= 0:
            raise ValueError("Preview coordinates are too far apart to draw")
        left = (_SIZE[0] - scale * width) / 2
        top = _DRAWING_TOP + (available_height - scale * height) / 2
        return cls(left, top, bounds.x_min_mm, bounds.y_max_mm, scale)

    def xy(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return (
            self.left + (x_mm - self.x_min) * self.pixels_per_mm,
            self.top + (self.y_max - y_mm) * self.pixels_per_mm,
        )

    def box(self, bounds: Bounds) -> tuple[float, float, float, float]:
        left, top = self.xy(bounds.x_min_mm, bounds.y_max_mm)
        right, bottom = self.xy(bounds.x_max_mm, bounds.y_min_mm)
        return left, top, right, bottom


def _grid_step(scale: float) -> float:
    minimum = _MIN_GRID_SPACING_PX / scale
    decade = 10.0 ** floor(log10(minimum))
    return next(decade * factor for factor in (1, 2, 5, 10) if decade * factor >= minimum)


def _ticks(low: float, high: float, step: float) -> Iterator[float]:
    for index in range(ceil(low / step), floor(high / step) + 1):
        yield index * step


def _draw_material(draw: ImageDraw.ImageDraw, view: _View, stock: Bounds, step: float) -> None:
    left, top, right, bottom = view.box(stock)
    draw.rectangle((left, top, right, bottom), fill=_STOCK)
    font = ImageFont.load_default(size=18)
    for value in _ticks(stock.x_min_mm, stock.x_max_mm, step):
        x, _ = view.xy(value, 0)
        draw.line((x, top, x, bottom), fill=_GRID)
        if left + 30 <= x <= right - 30 and bottom - top >= 26:
            draw.text((x, bottom - 8), f"{value:g}", font=font, fill=_TICK, anchor="ms")
    for value in _ticks(stock.y_min_mm, stock.y_max_mm, step):
        _, y = view.xy(0, value)
        draw.line((left, y, right, y), fill=_GRID)
        if top + 15 <= y <= bottom - 35 and right - left >= 68:
            draw.text((left + 8, y), f"{value:g}", font=font, fill=_TICK, anchor="lm")
    draw.rectangle((left, top, right, bottom), outline=_STOCK_EDGE, width=3)


def _draw_origin(draw: ImageDraw.ImageDraw, view: _View) -> None:
    x, y = view.xy(0, 0)
    right = x + _AXIS_LENGTH_PX
    top = max(y - _AXIS_LENGTH_PX, _DRAWING_TOP - 22)
    draw.line(((right, y), (x, y), (x, top)), fill=_ORIGIN, width=3)
    draw.polygon(((right, y), (right - 10, y - 5), (right - 10, y + 5)), fill=_ORIGIN)
    draw.polygon(((x, top), (x - 5, top + 10), (x + 5, top + 10)), fill=_ORIGIN)
    draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=_ORIGIN)
    font = ImageFont.load_default(size=20)
    for position, label, anchor in (
        ((right + 5, y), "+X", "lm"),
        ((x, top - 5), "+Y", "ms"),
        ((x - 9, y + 8), "0, 0", "rt"),
    ):
        draw.text(
            position,
            label,
            font=font,
            fill=_ORIGIN,
            anchor=anchor,
            stroke_width=2,
            stroke_fill=_STOCK,
        )


def _draw_contour(draw: ImageDraw.ImageDraw, view: _View, contour: _Contour) -> None:
    stroke = max(1, round(contour.stroke_mm * view.pixels_per_mm))
    if contour.radius_mm is not None:
        draw.ellipse(view.box(contour.bounds), outline=_CONTOUR, width=stroke)
        return
    points = tuple(view.xy(point.x_mm, point.y_mm) for point in contour.points)
    draw.line((*points, points[0]), fill=_CONTOUR, width=stroke, joint="curve")


def _draw_key(draw: ImageDraw.ImageDraw, setup: PreviewSetup, step: float) -> None:
    title_font = ImageFont.load_default(size=38)
    label_font = ImageFont.load_default(size=24)
    draw.text((_MARGIN, 28), setup.machine.machine_id, font=title_font, fill=_TEXT)
    draw.text(
        (_MARGIN, 74), f"Work coordinates · grid {step:g} mm", font=label_font, fill=_TRAVEL_EDGE
    )
    x = _MARGIN
    for label, fill, edge in (
        (setup.travel_label, _TRAVEL, _TRAVEL_EDGE),
        ("Usable material", _STOCK, _STOCK_EDGE),
        ("Compiled plot", _CONTOUR, _CONTOUR),
    ):
        draw.rectangle((x, 1024, x + 22, 1046), fill=fill, outline=edge, width=2)
        draw.text((x + 34, 1035), label, anchor="lm", font=label_font, fill=_TEXT)
        x += round(label_font.getlength(label)) + 76


def render_preview(blueprint: Path, destination: Path, setup: PreviewSetup) -> None:
    contour = _read_contour(blueprint)
    travel = setup.travel
    areas = (travel, setup.stock, contour.bounds, Bounds(0, 0, 0, 0))
    view = _View.fit(
        Bounds(
            min(box.x_min_mm for box in areas),
            min(box.y_min_mm for box in areas),
            max(box.x_max_mm for box in areas),
            max(box.y_max_mm for box in areas),
        )
    )
    step = _grid_step(view.pixels_per_mm)
    with Image.new("RGB", _SIZE, _BACKGROUND) as image:
        draw = ImageDraw.Draw(image)
        frame = view.box(travel)
        draw.rectangle(frame, fill=_TRAVEL)
        _draw_material(draw, view, setup.stock, step)
        draw.rectangle(frame, outline=_TRAVEL_EDGE, width=3)
        _draw_contour(draw, view, contour)
        _draw_origin(draw, view)
        _draw_key(draw, setup, step)
        _write_png(image, destination)


def _write_png(image: Image.Image, destination: Path) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            image.save(stream, format="PNG")
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
