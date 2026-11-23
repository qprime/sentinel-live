from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from enum import StrEnum
from math import isfinite
from pathlib import Path
from tempfile import mkdtemp

from sentinel_live.modes import PartMode


class CompileOutcome(StrEnum):
    READY = "ready"
    DESIGN_REJECTED = "design_rejected"
    ERROR = "error"


@dataclass(frozen=True)
class CompileConfig:
    mill_ui_root: Path
    python: Path
    jobs_root: Path
    machine_profile: str | None = None

    def __post_init__(self) -> None:
        if self.machine_profile is not None and not self.machine_profile.strip():
            raise ValueError("Machine profile must be a nonempty name")


@dataclass(frozen=True)
class PlotOptions:
    stroke_width_mm: float | None = None
    svg_stroke_id: str | None = None

    def __post_init__(self) -> None:
        width = self.stroke_width_mm
        if width is not None and (not isfinite(width) or width <= 0):
            raise ValueError("Plot stroke width must be finite and positive")
        if self.svg_stroke_id is not None and not self.svg_stroke_id.strip():
            raise ValueError("Blueprint stroke ID must be nonempty")


@dataclass(frozen=True)
class CompileResult:
    outcome: CompileOutcome
    output_dir: Path | None = None
    programs: tuple[Path, ...] = ()
    blueprints: tuple[Path, ...] = ()
    returncode: int | None = None
    stderr: str = ""
    diagnostic: str = ""
    mode: PartMode = PartMode.MILL
    machine_profile: str | None = None


def compile_pml(
    source: Path, config: CompileConfig, *, plot: PlotOptions | None = None
) -> CompileResult:
    mode = PartMode.MILL if plot is None else PartMode.PLOT
    machine_profile = config.machine_profile
    if plot is not None and machine_profile is None:
        return CompileResult(
            CompileOutcome.ERROR, diagnostic="Fixed-Z plotting requires --machine", mode=mode
        )
    input_path = source.absolute()
    if not input_path.is_file():
        return CompileResult(
            CompileOutcome.ERROR,
            diagnostic=f"Input file not found: {input_path}",
            mode=mode,
            machine_profile=machine_profile,
        )

    output_dir: Path | None = None
    try:
        jobs_root = config.jobs_root.resolve()
        jobs_root.mkdir(parents=True, exist_ok=True)
        output_dir = Path(mkdtemp(prefix="compile-", dir=jobs_root)) / "output"
        compiler_args: list[str] = []
        if machine_profile is not None:
            compiler_args.extend(("--machine", machine_profile))
        if plot is not None:
            compiler_args.append("--plot")
            if plot.stroke_width_mm is not None:
                compiler_args.extend(("--plot-stroke-width", str(plot.stroke_width_mm)))
            if plot.svg_stroke_id is not None:
                compiler_args.extend(("--plot-svg-stroke", plot.svg_stroke_id))
        process = subprocess.run(
            [
                str(config.python.absolute()),
                "-m",
                "cli.mill",
                "--input",
                str(input_path),
                "--out",
                str(output_dir),
                *compiler_args,
            ],
            cwd=config.mill_ui_root,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        return replace(
            _classify_compile(output_dir, process, mode), machine_profile=machine_profile
        )
    except OSError as error:
        return CompileResult(
            CompileOutcome.ERROR,
            output_dir,
            diagnostic=str(error),
            mode=mode,
            machine_profile=machine_profile,
        )


def _classify_compile(
    output_dir: Path, process: subprocess.CompletedProcess[str], mode: PartMode
) -> CompileResult:
    if process.returncode != 0:
        outcome = (
            CompileOutcome.DESIGN_REJECTED if process.returncode == 3 else CompileOutcome.ERROR
        )
        return CompileResult(
            outcome,
            output_dir,
            returncode=process.returncode,
            stderr=process.stderr,
            diagnostic=f"mill_ui exited with code {process.returncode}",
            mode=mode,
        )

    programs = tuple(sorted(output_dir.glob("*.nc")))
    blueprints = tuple(sorted(output_dir.glob("*.svg")))
    if mode is PartMode.PLOT and not (
        len(programs) == len(blueprints) == 1
        and programs[0].name.endswith(".plot.nc")
        and blueprints[0] == programs[0].with_suffix(".svg")
    ):
        return CompileResult(
            CompileOutcome.ERROR,
            output_dir,
            returncode=process.returncode,
            stderr=process.stderr,
            diagnostic="mill_ui did not write one matching plot program and preview",
            mode=mode,
        )
    for paths, name in ((programs, "program"), (blueprints, "blueprint")):
        if not paths or any(not path.is_file() or path.stat().st_size == 0 for path in paths):
            return CompileResult(
                CompileOutcome.ERROR,
                output_dir,
                returncode=process.returncode,
                stderr=process.stderr,
                diagnostic=f"mill_ui did not write a complete {name} output",
                mode=mode,
            )
    return CompileResult(
        CompileOutcome.READY,
        output_dir,
        programs,
        blueprints,
        process.returncode,
        process.stderr,
        mode=mode,
    )
