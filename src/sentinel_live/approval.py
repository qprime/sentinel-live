from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import file_digest, sha256
from math import isfinite
from pathlib import Path

from sentinel_live.compile import CompileOutcome, CompileResult
from sentinel_live.modes import PartMode


@dataclass(frozen=True)
class MarkerRun:
    entry_x_mm: float
    entry_y_mm: float
    retract_z_mm: float

    def __post_init__(self) -> None:
        for value in (self.entry_x_mm, self.entry_y_mm, self.retract_z_mm):
            if isinstance(value, bool) or not isfinite(value):
                raise ValueError("Marker entry and retract must be finite millimeter values")
        if self.retract_z_mm <= 0:
            raise ValueError("Marker retract must be above work Z zero")

    def fields(self) -> dict[str, object]:
        return {
            "managed": "marker",
            "entry_work_mm": {"x": self.entry_x_mm, "y": self.entry_y_mm},
            "retract_z_mm": self.retract_z_mm,
        }

    def sender_arguments(self) -> tuple[str, ...]:
        return (
            "--managed",
            "marker",
            "--entry-x",
            str(self.entry_x_mm),
            "--entry-y",
            str(self.entry_y_mm),
            "--retract-z",
            str(self.retract_z_mm),
        )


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
    marker_run: MarkerRun | None = None

    def fields(self) -> dict[str, object]:
        return {
            "revision": str(self.revision),
            "program": str(self.program),
            "blueprint": str(self.blueprint),
            "machine_id": self.machine_id,
            "mode": self.mode,
            "program_sha256": self.program_sha256,
            "blueprint_sha256": self.blueprint_sha256,
            "machine_profile": self.machine_profile,
            "machine_profile_sha256": self.machine_profile_sha256,
            **(self.marker_run.fields() if self.marker_run else {}),
        }

    @property
    def approval_id(self) -> str:
        encoded = json.dumps(self.fields(), sort_keys=True, separators=(",", ":")).encode()
        return sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PartApproval:
    reviewed_part: ReviewedPart


def artifact_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare_review(
    result: CompileResult, machine_id: str, marker_run: MarkerRun | None = None
) -> ReviewedPart:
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
    if marker_run is not None and result.mode is not PartMode.PLOT:
        raise ValueError("Managed marker review requires a plot compile")
    program, blueprint = result.programs[0], result.blueprints[0]
    if program.parent != result.output_dir or blueprint.parent != result.output_dir:
        raise ValueError("Review artifacts must belong to the compile revision")
    return ReviewedPart(
        result.output_dir.parent,
        program,
        blueprint,
        machine_id,
        result.mode,
        artifact_sha256(program),
        artifact_sha256(blueprint),
        result.machine_profile,
        result.machine_profile_sha256,
        marker_run,
    )


def confirm_review(review: ReviewedPart, *, approved: bool) -> PartApproval | None:
    if not approved:
        return None
    return PartApproval(review)


def approval_matches(approval: PartApproval | None, result: CompileResult, machine_id: str) -> bool:
    if approval is None:
        return False
    try:
        return approval.reviewed_part == prepare_review(
            result, machine_id, approval.reviewed_part.marker_run
        )
    except (ValueError, OSError):
        return False
