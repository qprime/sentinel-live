from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from sentinel_live.compile import CompileOutcome, CompileResult
from sentinel_live.modes import PartMode


@dataclass(frozen=True)
class ReviewedPart:
    revision: Path
    program: Path
    blueprint: Path
    machine_id: str
    mode: PartMode
    program_sha256: str
    blueprint_sha256: str
    machine_profile: str | None = None
    machine_profile_sha256: str | None = None


@dataclass(frozen=True)
class PartApproval:
    reviewed_part: ReviewedPart


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare_review(result: CompileResult, machine_id: str) -> ReviewedPart:
    if result.outcome is not CompileOutcome.READY or result.output_dir is None:
        raise ValueError("Review requires a successful compile")
    if len(result.programs) != 1 or len(result.blueprints) != 1:
        raise ValueError("Review requires one program and one blueprint")
    if not machine_id:
        raise ValueError("Review requires a target machine")
    if result.machine_id is not None and result.machine_id != machine_id:
        raise ValueError("Review target must match the machine selected for compilation")
    if result.mode is PartMode.PLOT and not result.machine_profile:
        raise ValueError("Plot review requires the profile used for compilation")
    program, blueprint = result.programs[0], result.blueprints[0]
    if program.parent != result.output_dir or blueprint.parent != result.output_dir:
        raise ValueError("Review artifacts must belong to the compile revision")
    return ReviewedPart(
        result.output_dir.parent,
        program,
        blueprint,
        machine_id,
        result.mode,
        _digest(program),
        _digest(blueprint),
        result.machine_profile,
        result.machine_profile_sha256,
    )


def confirm_review(review: ReviewedPart, *, approved: bool) -> PartApproval | None:
    if not approved:
        return None
    return PartApproval(review)


def approval_matches(approval: PartApproval | None, result: CompileResult, machine_id: str) -> bool:
    if approval is None:
        return False
    try:
        return approval.reviewed_part == prepare_review(result, machine_id)
    except (ValueError, OSError):
        return False
