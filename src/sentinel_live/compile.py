from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from enum import StrEnum
from math import isfinite
from os import environ
from pathlib import Path
from tempfile import mkdtemp

from sentinel_live.machine_registry import MachineSelection, load_planning_profile
from sentinel_live.modes import PartMode
from sentinel_live.pen_review import PenReview, read_pen_review

_MACHINES_DIR_VARIABLE = "MILL_UI_MACHINES_DIR"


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
    machine_selection: MachineSelection | None = None

    def __post_init__(self) -> None:
        if self.machine_profile is not None and not self.machine_profile.strip():
            raise ValueError("Machine profile must be a nonempty name")
        if self.machine_profile is not None and self.machine_selection is not None:
            raise ValueError("Choose either a registry machine or a mill_ui machine profile")


@dataclass(frozen=True)
class PlotOptions:
    tool_id: str
    clearance_mm: float | None = None
    svg_stroke_id: str | None = None

    def __post_init__(self) -> None:
        if not self.tool_id.strip():
            raise ValueError("Select an installed pen with --pen ID")
        clearance = self.clearance_mm
        if clearance is not None and (not isfinite(clearance) or clearance <= 0):
            raise ValueError("Plot clearance must be finite and positive")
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
    machine_id: str | None = None
    machine_profile_sha256: str | None = None
    pen_review: PenReview | None = None


def compile_pml(
    source: Path, config: CompileConfig, *, plot: PlotOptions | None = None
) -> CompileResult:
    mode = PartMode.MILL if plot is None else PartMode.PLOT
    machine_profile = config.machine_profile
    selection = config.machine_selection
    machine_id = selection.machine_id if selection is not None else None
    if plot is not None and machine_profile is None and selection is None:
        return CompileResult(
            CompileOutcome.ERROR,
            diagnostic="Pen plotting requires --machine or a registry machine",
            mode=mode,
        )
    input_path = source.absolute()
    if not input_path.is_file():
        return CompileResult(
            CompileOutcome.ERROR,
            diagnostic=f"Input file not found: {input_path}",
            mode=mode,
            machine_profile=machine_profile,
            machine_id=machine_id,
        )

    output_dir: Path | None = None
    profile_sha256: str | None = None
    compiler_env: dict[str, str] | None = None
    try:
        if selection is not None:
            profile = load_planning_profile(selection)
            machine_profile = profile.name
            override = environ.get(_MACHINES_DIR_VARIABLE)
            configured_dir = Path(override).expanduser() if override else Path("machines")
            machines_dir = (config.mill_ui_root / configured_dir).resolve()
            profile.verify(machines_dir)
            profile_sha256 = profile.sha256
            compiler_env = {**environ, _MACHINES_DIR_VARIABLE: str(machines_dir)}
        jobs_root = config.jobs_root.resolve()
        jobs_root.mkdir(parents=True, exist_ok=True)
        output_dir = Path(mkdtemp(prefix="compile-", dir=jobs_root)) / "output"
        compiler_args: list[str] = []
        if machine_profile is not None:
            compiler_args.extend(("--machine", machine_profile))
        if plot is not None:
            compiler_args.extend(("--plot", "--pen", plot.tool_id))
            if plot.clearance_mm is not None:
                compiler_args.extend(("--plot-clearance", str(plot.clearance_mm)))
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
            env=compiler_env,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        result = _classify_compile(output_dir, process, mode)
        if plot is not None and result.outcome is CompileOutcome.READY:
            assert machine_profile is not None
            try:
                pen_review = read_pen_review(
                    result.programs[0],
                    result.blueprints[0],
                    machine_profile=machine_profile,
                    tool_id=plot.tool_id,
                )
            except (OSError, ValueError) as error:
                result = replace(
                    result,
                    outcome=CompileOutcome.ERROR,
                    programs=(),
                    blueprints=(),
                    diagnostic=str(error),
                )
            else:
                result = replace(result, pen_review=pen_review)
        return replace(
            result,
            machine_profile=machine_profile,
            machine_id=machine_id,
            machine_profile_sha256=profile_sha256,
        )
    except (OSError, ValueError) as error:
        return CompileResult(
            CompileOutcome.ERROR,
            output_dir,
            diagnostic=str(error),
            mode=mode,
            machine_profile=machine_profile,
            machine_id=machine_id,
            machine_profile_sha256=profile_sha256,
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
