from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import StrEnum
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


def compile_pml(source: Path, config: CompileConfig) -> CompileResult:
    input_path = source.absolute()
    if not input_path.is_file():
        return CompileResult(CompileOutcome.ERROR, diagnostic=f"Input file not found: {input_path}")

    output_dir: Path | None = None
    try:
        jobs_root = config.jobs_root.resolve()
        jobs_root.mkdir(parents=True, exist_ok=True)
        output_dir = Path(mkdtemp(prefix="compile-", dir=jobs_root)) / "output"
        process = subprocess.run(
            [
                str(config.python.absolute()),
                "-m",
                "cli.mill",
                "--input",
                str(input_path),
                "--out",
                str(output_dir),
            ],
            cwd=config.mill_ui_root,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        return _classify_compile(output_dir, process)
    except OSError as error:
        return CompileResult(CompileOutcome.ERROR, output_dir, diagnostic=str(error))


def _classify_compile(output_dir: Path, process: subprocess.CompletedProcess[str]) -> CompileResult:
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
        )

    programs = tuple(sorted(output_dir.glob("*.nc")))
    blueprints = tuple(sorted(output_dir.glob("*.svg")))
    for paths, name in ((programs, "program"), (blueprints, "blueprint")):
        if not paths or any(not path.is_file() or path.stat().st_size == 0 for path in paths):
            return CompileResult(
                CompileOutcome.ERROR,
                output_dir,
                returncode=process.returncode,
                stderr=process.stderr,
                diagnostic=f"mill_ui did not write a complete {name} output",
            )
    return CompileResult(
        CompileOutcome.READY,
        output_dir,
        programs,
        blueprints,
        process.returncode,
        process.stderr,
    )
