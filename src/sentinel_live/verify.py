from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from math import hypot, isclose, isfinite
from typing import cast

from sentinel_live.approval import MarkerRun
from sentinel_live.commands import MachineCommand, PositionFrame
from sentinel_live.shop import Point

SENDER_SCHEMA_VERSION = 1
# Match Sender's managed position tolerance for the XY zero readback.
_MANAGED_XY_TOLERANCE_MM = 0.04
_FLOAT_ROUNDOFF_MM = 1e-9


class VerificationOutcome(StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"
    REJECTED = "rejected"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class OperationIdentity:
    service_id: str
    operation_id: str
    run_id: str | None = None

    def __post_init__(self) -> None:
        if not self.service_id or not self.operation_id or self.run_id == "":
            raise ValueError("Service, operation, and supplied run IDs must be nonempty")


@dataclass(frozen=True)
class CommandPosition:
    frame: PositionFrame
    x_mm: float
    y_mm: float
    z_mm: float

    def fields(self) -> dict[str, dict[str, float]]:
        return {f"{self.frame}_position_mm": {"x": self.x_mm, "y": self.y_mm, "z": self.z_mm}}


@dataclass(frozen=True)
class WorkXyEvidence:
    observed: Point
    expected: Point | None
    restored: bool

    def fields(self) -> dict[str, object]:
        return {
            "observed_xy_mm": {"x": self.observed.x_mm, "y": self.observed.y_mm},
            "expected_xy_mm": (
                {"x": self.expected.x_mm, "y": self.expected.y_mm}
                if self.expected is not None
                else None
            ),
            "restored": self.restored,
        }


@dataclass(frozen=True)
class Verification:
    identity: OperationIdentity
    outcome: VerificationOutcome = VerificationOutcome.UNCERTAIN
    expected_lines: int | None = None
    completed_lines: int | None = None
    controller_state: str | None = None
    alarm: int | None = None
    diagnostic: str = ""

    command_position: CommandPosition | None = None
    work_xy: WorkXyEvidence | None = None
    final_work: CommandPosition | None = None

    def raised_return_fields(self) -> dict[str, object]:
        """Report the measured return from the matching marker operation."""
        position = self.final_work
        if position is None:
            return {}
        return {"final_work_mm": {"x": position.x_mm, "y": position.y_mm, "z": position.z_mm}}

    def result_line(self) -> str:
        fields: dict[str, object] = {
            "step": "verify",
            "outcome": self.outcome,
            "operation_id": self.identity.operation_id,
            "run_id": self.identity.run_id,
            "expected_lines": self.expected_lines,
            "completed_lines": self.completed_lines,
            "controller_state": self.controller_state,
            "alarm": self.alarm,
            **self.raised_return_fields(),
        }
        if self.command_position is not None:
            fields.update(self.command_position.fields())
        if self.work_xy is not None:
            fields.update(self.work_xy.fields())
        return json.dumps(fields, separators=(",", ":"))


def _object(value: object) -> Mapping[str, object]:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return {}


def _load(raw: str) -> Mapping[str, object]:
    return _object(json.loads(raw))


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def sender_service_id(reply: Mapping[str, object]) -> str | None:
    service_id = reply.get("service_id")
    if (
        _count(reply.get("schema_version")) == SENDER_SCHEMA_VERSION
        and isinstance(service_id, str)
        and service_id
    ):
        return service_id
    return None


def sender_failure_outcome(outcome: object) -> VerificationOutcome | None:
    if outcome in ("rejected", "conflict"):
        return VerificationOutcome.REJECTED
    if outcome in ("failed", "cancelled", "stopped", "aborted", "interrupted", "unavailable"):
        return VerificationOutcome.FAILED
    return None


def command_allowed(command: MachineCommand, raw: str, service_id: str) -> bool:
    try:
        reply = _load(raw)
    except (ValueError, RecursionError):
        return False
    state = _object(reply.get("state"))
    controller = _object(state.get("controller"))
    controller_state = controller.get("state")
    connection = state.get("connection")
    alarm_readable = (
        controller_state == "Alarm"
        and connection == "suspended"
        and state.get("connection_reason") == "controller alarm"
    )
    return (
        sender_service_id(reply) == service_id
        and reply.get("outcome") == "completed"
        and (connection == "ready" or alarm_readable)
        and controller.get("fresh") is True
        and controller_state in command.allowed_from
        and (
            not command.requires_verified_jog_envelope
            or (state.get("verified_jog_envelope") is True and _verified_machine_reference(state))
        )
    )


def _terminal_check(reply: Mapping[str, object], report: Verification) -> Verification | None:
    identity = report.identity
    outcome = reply.get("outcome")
    operation_id = reply.get("operation_id")
    run_id = reply.get("run_id")
    if (
        sender_service_id(reply) != identity.service_id
        or (operation_id is not None and operation_id != identity.operation_id)
        or (run_id is not None and run_id != identity.run_id)
    ):
        return replace(report, diagnostic="Reply schema or operation identity did not match")

    message = reply.get("reason")
    reason = message if isinstance(message, str) and message else f"Sender outcome: {outcome}"
    failure = sender_failure_outcome(outcome)
    if failure is not None:
        return replace(report, outcome=failure, diagnostic=reason)
    if operation_id != identity.operation_id or run_id != identity.run_id:
        return replace(report, diagnostic="Reply lacks the expected operation or run identity")
    if outcome == "accepted":
        return replace(report, outcome=VerificationOutcome.PENDING, diagnostic=reason)
    if outcome != "completed":
        return replace(report, diagnostic=reason)
    return None


def _result_details(
    reply: Mapping[str, object], report: Verification
) -> tuple[Mapping[str, object], Verification]:
    state = _object(reply.get("state_after"))
    controller = _object(state.get("controller"))
    state_name = controller.get("state")
    return state, replace(
        report,
        controller_state=state_name if isinstance(state_name, str) else None,
        alarm=_count(state.get("alarm")),
    )


def _confirmed_state(state: Mapping[str, object], expected: str) -> bool:
    controller = _object(state.get("controller"))
    return (
        controller.get("fresh") is True
        and controller.get("state") == expected
        and "alarm" in state
        and state["alarm"] is None
    )


def verify_part(
    raw: str, identity: OperationIdentity, marker_run: MarkerRun | None = None
) -> Verification:
    report = Verification(identity)
    if identity.run_id is None:
        return replace(report, diagnostic="Part verification requires a run ID")
    try:
        reply = _load(raw)
    except (ValueError, RecursionError):
        return replace(report, diagnostic="Sender reply is not valid JSON")
    state, report = _result_details(reply, report)
    terminal = _terminal_check(reply, report)
    if terminal is not None:
        return terminal

    job = _object(state.get("job"))
    progress = _object(job.get("progress"))
    expected = _count(job.get("total_lines"))
    completed = _count(progress.get("completed"))
    report = replace(report, expected_lines=expected, completed_lines=completed)
    if (
        job.get("run_id") != identity.run_id
        or job.get("state") != "completed"
        or not _confirmed_state(state, "Idle")
        or not expected
        or any(
            _count(progress.get(k)) != expected for k in ("transmitted", "accepted", "completed")
        )
    ):
        return replace(report, diagnostic="Terminal reply lacks confirmed completion evidence")
    details = _object(reply.get("details"))
    if marker_run is not None:
        entry = _object(details.get("entry_work"))
        if (
            details.get("managed") != "marker"
            or _finite_number(entry.get("x_mm")) != marker_run.entry_x_mm
            or _finite_number(entry.get("y_mm")) != marker_run.entry_y_mm
            or _finite_number(details.get("retract_z_mm")) != marker_run.retract_z_mm
        ):
            return replace(report, diagnostic="Terminal marker result does not match approval")
        final = _read_position(_object(details.get("final_work")), PositionFrame.WORK)
        if final is None:
            return replace(report, diagnostic="Terminal marker result lacks a final work position")
        report = replace(report, final_work=final)
        if final.z_mm < marker_run.retract_z_mm and not isclose(
            final.z_mm, marker_run.retract_z_mm, rel_tol=0, abs_tol=_FLOAT_ROUNDOFF_MM
        ):
            return replace(
                report,
                diagnostic=(
                    f"Marker returned at work Z {final.z_mm:.12g} mm, "
                    f"below the approved {marker_run.retract_z_mm:.12g} mm"
                ),
            )
        if hypot(final.x_mm, final.y_mm) > _MANAGED_XY_TOLERANCE_MM:
            return replace(
                report, diagnostic="Terminal marker result is outside work XY zero tolerance"
            )
    elif details.get("managed") == "marker":
        return replace(
            report, diagnostic="Marker verification requires the approved entry and retract"
        )
    return replace(report, outcome=VerificationOutcome.COMPLETED)


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if isfinite(value) else None
    except OverflowError:
        return None


def _command_position(state: Mapping[str, object], frame: PositionFrame) -> CommandPosition | None:
    position = _object(_object(state.get("position")).get(frame))
    return _read_position(position, frame)


def _read_position(position: Mapping[str, object], frame: PositionFrame) -> CommandPosition | None:
    x = _finite_number(position.get("x_mm"))
    y = _finite_number(position.get("y_mm"))
    z = _finite_number(position.get("z_mm"))
    if x is None or y is None or z is None:
        return None
    return CommandPosition(frame, x, y, z)


def _verified_machine_reference(state: Mapping[str, object]) -> bool:
    return (
        state.get("machine_reference") is True
        and _command_position(state, PositionFrame.MACHINE) is not None
    )


def _work_xy_point(value: object) -> Point | None:
    point = _object(value)
    x = _finite_number(point.get("x_mm"))
    y = _finite_number(point.get("y_mm"))
    return Point(x, y) if x is not None and y is not None else None


def _work_xy_evidence(reply: Mapping[str, object]) -> WorkXyEvidence | None:
    details = _object(reply.get("details"))
    if details.get("work_system") != 54:
        return None
    observed = _work_xy_point(details.get("observed_xy_mm"))
    restored = details.get("restored")
    if observed is None or not isinstance(restored, bool):
        return None
    expected = _work_xy_point(details.get("expected_xy_mm"))
    return WorkXyEvidence(observed, expected, restored)


def verify_command(
    raw: str, identity: OperationIdentity, command: MachineCommand, *, machine_id: str | None = None
) -> Verification:
    report = Verification(identity)
    try:
        reply = _load(raw)
    except (ValueError, RecursionError):
        return replace(report, diagnostic="Sender reply is not valid JSON")
    state, report = _result_details(reply, report)
    if command.accepts_work_xy and (
        sender_service_id(reply) == identity.service_id
        and reply.get("operation_id") == identity.operation_id
        and reply.get("command") == command.name
        and (machine_id is None or state.get("machine_id") == machine_id)
    ):
        report = replace(report, work_xy=_work_xy_evidence(reply))
    terminal = _terminal_check(reply, report)
    if terminal is not None:
        return terminal
    if reply.get("command") != command.name or (
        machine_id is not None and state.get("machine_id") != machine_id
    ):
        return replace(
            report, diagnostic="Terminal reply identifies a different command or machine"
        )
    if not _confirmed_state(state, command.expected_state) or (
        command.requires_machine_reference and not _verified_machine_reference(state)
    ):
        return replace(report, diagnostic="Terminal reply lacks required command evidence")
    if command.accepts_work_xy:
        offset = _work_xy_point(_object(state.get("position")).get("offset"))
        if report.work_xy is None or offset != report.work_xy.observed:
            return replace(report, diagnostic="Terminal reply lacks confirmed G54 XY evidence")
    position = None
    if command.result_position is not None:
        position = _command_position(state, command.result_position)
        if position is None:
            return replace(report, diagnostic="Terminal reply lacks the confirmed position")
    return replace(report, outcome=VerificationOutcome.COMPLETED, command_position=position)
