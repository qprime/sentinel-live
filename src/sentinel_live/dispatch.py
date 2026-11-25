from __future__ import annotations

import json
from dataclasses import dataclass, replace
from math import hypot, isfinite
from time import monotonic, sleep
from uuid import uuid4

from sentinel_live.commands import CommandArguments, MachineCommand
from sentinel_live.submit import SenderEndpoint
from sentinel_live.verify import (
    OperationIdentity,
    Verification,
    VerificationOutcome,
    command_allowed,
    sender_failure_outcome,
    sender_service_id,
    verify_command,
)

_POLL_SECONDS = 0.2
_WORK_XY_TOLERANCE_MM = 0.01
_NO_ARGUMENTS = CommandArguments()


@dataclass(frozen=True)
class DispatchResult:
    command: str
    machine_id: str
    outcome: VerificationOutcome = VerificationOutcome.REJECTED
    service_id: str | None = None
    request_id: str | None = None
    verification: Verification | None = None
    diagnostic: str = ""
    arguments: CommandArguments = _NO_ARGUMENTS

    def fields(self) -> dict[str, object]:
        verification = self.verification
        fields: dict[str, object] = {
            "step": "command",
            "command": self.command,
            "machine_id": self.machine_id,
            "outcome": self.outcome,
            "service_id": self.service_id,
            "request_id": self.request_id,
            "operation_id": verification.identity.operation_id if verification else None,
            "controller_state": verification.controller_state if verification else None,
            "alarm": verification.alarm if verification else None,
        }

        if self.arguments.axis is not None:
            fields["axis"] = self.arguments.axis
        if self.arguments.distance_mm is not None:
            fields["distance_mm"] = self.arguments.distance_mm
        if (
            self.outcome is VerificationOutcome.COMPLETED
            and verification is not None
            and verification.command_position is not None
        ):
            fields.update(verification.command_position.fields())
        if verification is not None and verification.work_xy is not None:
            fields.update(verification.work_xy.fields())
        return fields


def _observe(
    result: DispatchResult, command: MachineCommand, reply: dict[str, object]
) -> DispatchResult:
    service_id = sender_service_id(reply)
    if service_id is None or service_id != result.service_id:
        return replace(
            result,
            outcome=VerificationOutcome.UNCERTAIN,
            diagnostic="Sender reply came from a different service instance",
        )

    operation = reply.get("operation_id")
    if operation is None and result.verification is None and reply.get("request_id") is None:
        failure = sender_failure_outcome(reply.get("outcome"))
        if failure is not None:
            return replace(
                result,
                outcome=failure,
                diagnostic=str(reply.get("reason") or "Sender refused the command"),
            )

    run_id = reply.get("run_id")
    if (
        not isinstance(operation, str)
        or not operation
        or (run_id is not None and (not isinstance(run_id, str) or not run_id))
        or reply.get("request_id") != result.request_id
        or reply.get("command") != command.name
    ):
        return replace(
            result,
            outcome=VerificationOutcome.UNCERTAIN,
            diagnostic="Sender reply did not identify the requested command",
        )
    identity = OperationIdentity(service_id, operation, run_id)
    if result.verification is not None and result.verification.identity != identity:
        return replace(
            result,
            outcome=VerificationOutcome.UNCERTAIN,
            diagnostic="Sender operation identity changed while checking the result",
        )
    verified = verify_command(json.dumps(reply), identity, command, machine_id=result.machine_id)
    if verified.outcome is VerificationOutcome.COMPLETED and verified.work_xy is not None:
        observed = verified.work_xy.observed
        expected = result.arguments.work_xy
        if (verified.work_xy.restored and not result.arguments.restore) or (
            expected is not None
            and hypot(observed.x_mm - expected.x_mm, observed.y_mm - expected.y_mm)
            > _WORK_XY_TOLERANCE_MM
        ):
            verified = replace(
                verified,
                outcome=VerificationOutcome.UNCERTAIN,
                diagnostic="Sender G54 evidence conflicts with the requested operation",
            )
    return replace(
        result, outcome=verified.outcome, verification=verified, diagnostic=verified.diagnostic
    )


def dispatch_command(
    command: MachineCommand,
    endpoint: SenderEndpoint,
    machine_id: str,
    *,
    wait_seconds: float,
    arguments: CommandArguments = _NO_ARGUMENTS,
) -> DispatchResult:
    result = DispatchResult(command.name, machine_id)
    try:
        command.validate_arguments(arguments)
    except ValueError as error:
        return replace(result, diagnostic=str(error))
    result = replace(result, arguments=arguments)
    if not isfinite(wait_seconds) or wait_seconds < 0:
        return replace(result, diagnostic="Wait duration must be finite and nonnegative")
    if command.keep_connection and wait_seconds == 0:
        return replace(result, diagnostic=f"{command.name} requires a positive wait duration")
    try:
        status = endpoint.call("status")
    except (OSError, ValueError) as error:
        return replace(result, diagnostic=str(error))
    service_id = sender_service_id(status)
    state = status.get("state")
    if service_id is None or not isinstance(state, dict):
        return replace(result, diagnostic="Sender status is missing or unverified")
    if state.get("machine_id") != machine_id:
        return replace(result, diagnostic="Sender machine ID does not match the requested target")
    if not command_allowed(command, json.dumps(status), service_id):
        return replace(result, diagnostic="Sender status is stale, unavailable, or disallowed")

    # The request ID correlates one explicit invocation with its Sender evidence.
    request_id = uuid4().hex
    result = replace(
        result, service_id=service_id, request_id=request_id, outcome=VerificationOutcome.UNCERTAIN
    )
    try:
        fence = ("--service-id", service_id, "--request-id", request_id)
        sender_arguments = arguments.sender_arguments()
        if command.keep_connection:
            # Sender cancels the motion if its originating client disconnects.
            reply = endpoint.call(
                command.name, *sender_arguments, *fence, timeout_seconds=wait_seconds
            )
            return _observe(result, command, reply)
        reply = endpoint.call(command.name, *sender_arguments, "--submit", *fence)
        result = _observe(result, command, reply)
        if result.outcome is not VerificationOutcome.PENDING or wait_seconds == 0:
            return result
        assert result.verification is not None
        operation_id = result.verification.identity.operation_id
        deadline = monotonic() + wait_seconds
        while monotonic() < deadline:
            reply = endpoint.call("operation", operation_id)
            result = _observe(result, command, reply)
            if result.outcome is not VerificationOutcome.PENDING:
                return result
            sleep(min(_POLL_SECONDS, max(0, deadline - monotonic())))
    except (OSError, ValueError, KeyboardInterrupt) as error:
        return replace(
            result,
            outcome=VerificationOutcome.UNCERTAIN,
            diagnostic=str(error) or "Interrupted after command dispatch",
        )
    return replace(
        result,
        outcome=VerificationOutcome.UNCERTAIN,
        diagnostic="Wait ended before Sender confirmed command completion",
    )
