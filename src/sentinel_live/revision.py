from __future__ import annotations

import json
from pathlib import Path

from sentinel_live.approval import artifact_sha256
from sentinel_live.compile import CompileOutcome, CompileResult
from sentinel_live.modes import PartMode
from sentinel_live.pen_review import read_pen_review

_RECORD = "compile.json"


def record_compile(result: CompileResult) -> None:
    """Record the CLI compile in its private workspace for later review."""
    if result.output_dir is None:
        return
    record = {
        "outcome": result.outcome,
        "mode": result.mode,
        "machine_id": result.machine_id,
        "machine_profile": result.machine_profile,
        "machine_profile_sha256": result.machine_profile_sha256,
        "programs": [path.name for path in result.programs],
        "blueprints": [path.name for path in result.blueprints],
        "diagnostic": result.diagnostic,
    }
    pen = result.pen_review
    if len(result.programs) == len(result.blueprints) == 1:
        program, blueprint = result.programs[0], result.blueprints[0]
        record["program_sha256"] = artifact_sha256(program)
        record["blueprint_sha256"] = pen.blueprint_sha256 if pen else artifact_sha256(blueprint)
    if pen is not None:
        record["pen_tool_id"] = pen.tool_id
        record["pen_review_sha256"] = pen.sha256
    with (result.output_dir.parent / _RECORD).open("x", encoding="utf-8") as stream:
        json.dump(record, stream)


def _optional_text(value: object) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise ValueError("Compile record contains invalid text")


def _artifact(output: Path, filenames: object, suffix: str) -> Path:
    if not isinstance(filenames, list) or len(filenames) != 1:
        raise ValueError("Submission requires exactly one compiled program and one blueprint")
    name = filenames[0]
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(suffix):
        raise ValueError("Compile record contains an invalid artifact name")
    path = output / name
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"Artifact must be a file in the compile revision: {path}")
    return path


def load_compile(revision: Path) -> CompileResult:
    revision = revision.resolve(strict=True)
    try:
        record = json.loads((revision / _RECORD).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(
            f"No Live compile record in {revision}; compile the input again"
        ) from error
    if not isinstance(record, dict):
        raise ValueError("Compile record must be an object")
    if record.get("outcome") != CompileOutcome.READY:
        reason = _optional_text(record.get("diagnostic")) or "compile was unsuccessful"
        raise ValueError(f"Submission requires a successful compile: {reason}")
    output = revision / "output"
    program = _artifact(output, record.get("programs"), ".nc")
    blueprint = _artifact(output, record.get("blueprints"), ".svg")
    if artifact_sha256(program) != record.get("program_sha256"):
        raise ValueError("A compiled artifact changed; compile and review it again")
    raw_mode = _optional_text(record.get("mode"))
    if raw_mode is None:
        raise ValueError("Compile record does not specify the output mode")
    mode = PartMode(raw_mode)
    profile = _optional_text(record.get("machine_profile"))
    pen_review = None
    if mode is PartMode.PLOT:
        tool_id = _optional_text(record.get("pen_tool_id"))
        digest = _optional_text(record.get("pen_review_sha256"))
        if not tool_id or not profile or not digest:
            raise ValueError("Plot revision requires a fresh pen compile and approval")
        pen_review = read_pen_review(program, blueprint, machine_profile=profile, tool_id=tool_id)
        if pen_review.sha256 != digest:
            raise ValueError("Pen review record changed; compile and review it again")
    blueprint_digest = pen_review.blueprint_sha256 if pen_review else artifact_sha256(blueprint)
    if blueprint_digest != record.get("blueprint_sha256"):
        raise ValueError("A compiled artifact changed; compile and review it again")
    return CompileResult(
        CompileOutcome.READY,
        output,
        (program,),
        (blueprint,),
        mode=mode,
        machine_id=_optional_text(record.get("machine_id")),
        machine_profile=profile,
        machine_profile_sha256=_optional_text(record.get("machine_profile_sha256")),
        pen_review=pen_review,
    )
