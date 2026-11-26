from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from math import isfinite
from os import O_RDONLY, close, fsync
from os import open as open_fd
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic, sleep

from sentinel_live.approval import MarkerRun, PartApproval, approval_matches
from sentinel_live.compile import CompileResult
from sentinel_live.ssh_sender import SshSender
from sentinel_live.verify import (
    OperationIdentity,
    Verification,
    VerificationOutcome,
    sender_failure_outcome,
    sender_service_id,
    verify_part,
)

_RECEIPT = "receipt.json"
_TERMINAL = "terminal.json"
_IPC_TIMEOUT_SECONDS = 5
_SSH_IPC_TIMEOUT_SECONDS = 12
_POLL_SECONDS = 0.2
_MAX_EVENT_PAGES = 8
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SenderEndpoint:
    executable: Path
    socket: Path
    ssh: SshSender | None = None

    def call(self, *arguments: str, timeout_seconds: float | None = None) -> dict[str, object]:
        command = [str(self.executable), "--socket", str(self.socket), "--json", *arguments]
        timeout = _IPC_TIMEOUT_SECONDS
        if self.ssh is not None:
            command = self.ssh.command(command)
            timeout = _SSH_IPC_TIMEOUT_SECONDS
        try:
            process = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout if timeout_seconds is None else timeout_seconds,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"Sender {arguments[0]}: {error}") from error
        if self.ssh is not None and process.returncode == 255:
            detail = process.stderr.strip() or "SSH connection was lost"
            raise ValueError(f"Sender {arguments[0]} over SSH to {self.ssh.host}: {detail}")
        if process.stderr.strip():
            logger.warning("%s", process.stderr.rstrip())
        try:
            return _read_object(process.stdout)
        except (ValueError, RecursionError) as error:
            raise ValueError(f"Sender {arguments[0]} returned no valid JSON reply") from error


@dataclass(frozen=True)
class Attempt:
    request_id: str
    service_id: str
    machine_id: str
    socket: str
    program_sha256: str
    event_cursor: int
    ssh_host: str | None = None
    sender_executable: str | None = None
    remote_program: str | None = None
    marker_run: MarkerRun | None = None


@dataclass(frozen=True)
class Submission:
    outcome: VerificationOutcome
    diagnostic: str = ""
    attempt: Attempt | None = None
    verification: Verification | None = None

    def fields(self) -> dict[str, object]:
        attempt = self.attempt
        verification = self.verification
        identity = verification.identity if verification is not None else None
        return {
            "outcome": self.outcome,
            "machine_id": attempt.machine_id if attempt is not None else None,
            "service_id": attempt.service_id if attempt is not None else None,
            "request_id": attempt.request_id if attempt is not None else None,
            "operation_id": identity.operation_id if identity is not None else None,
            "run_id": identity.run_id if identity is not None else None,
            "expected_lines": verification.expected_lines if verification is not None else None,
            "completed_lines": verification.completed_lines if verification is not None else None,
            "controller_state": verification.controller_state if verification is not None else None,
            "alarm": verification.alarm if verification is not None else None,
            **(attempt.marker_run.fields() if attempt and attempt.marker_run else {}),
            **(verification.raised_return_fields() if verification is not None else {}),
        }


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _read_object(raw: str) -> dict[str, object]:
    value: object = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _reason(reply: dict[str, object], default: str) -> str:
    return _text(reply.get("reason")) or default


def _ready_service(endpoint: SenderEndpoint, machine_id: str) -> str:
    status = endpoint.call("status")
    service_id = sender_service_id(status)
    state = _object(status.get("state"))
    controller = _object(state.get("controller"))
    if service_id is None or status.get("outcome") != "completed":
        raise ValueError("Sender status did not identify a live service")
    if state.get("machine_id") != machine_id:
        raise ValueError("Sender machine ID does not match the approved target")
    if (
        state.get("connection") != "ready"
        or controller.get("fresh") is not True
        or controller.get("state") != "Idle"
        or "alarm" not in state
        or state["alarm"] is not None
    ):
        raise ValueError("Submission requires a ready Sender with fresh Idle and no alarm")
    return service_id


def _prepare_attempt(endpoint: SenderEndpoint, approval: PartApproval) -> Attempt:
    review = approval.reviewed_part
    service_id = _ready_service(endpoint, review.machine_id)
    before = endpoint.call("events", "--after", "0")
    cursor = _count(before.get("current_sequence"))
    if (
        sender_service_id(before) != service_id
        or before.get("outcome") != "completed"
        or cursor is None
    ):
        raise ValueError("Sender event cursor was unavailable or the service changed")
    return Attempt(
        review.approval_id,
        service_id,
        review.machine_id,
        str(endpoint.socket),
        review.program_sha256,
        cursor,
        ssh_host=endpoint.ssh.host if endpoint.ssh is not None else None,
        sender_executable=str(endpoint.executable) if endpoint.ssh is not None else None,
        marker_run=review.marker_run,
    )


def _attempt_dir(revision: Path) -> Path:
    return revision / "submission"


def _save_json(path: Path, record: dict[str, object]) -> None:
    # Atomic replacement lets reconciliation read independently of the sending process.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(record, stream)
            stream.flush()
            fsync(stream.fileno())
        except (OSError, ValueError):
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
        _sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _read_attempt(directory: Path) -> Attempt:
    record = _read_object((directory / "request.json").read_text(encoding="utf-8"))
    request = _text(record.get("request_id"))
    service = _text(record.get("service_id"))
    machine = _text(record.get("machine_id"))
    socket = _text(record.get("socket"))
    digest = _text(record.get("program_sha256"))
    cursor = _count(record.get("event_cursor"))
    if not request or not service or not machine or not socket or not digest or cursor is None:
        raise ValueError("Submission record is incomplete")
    if not Path(socket).is_absolute():
        raise ValueError("Submission record does not name an absolute Sender socket path")
    host = _text(record.get("ssh_host"))
    sender = _text(record.get("sender_executable"))
    remote_program = _text(record.get("remote_program"))
    if (host is None and (sender is not None or remote_program is not None)) or (
        host is not None
        and (
            sender is None
            or remote_program is None
            or not PurePosixPath(sender).is_absolute()
            or not PurePosixPath(remote_program).is_absolute()
        )
    ):
        raise ValueError("The remote submission record does not identify the Sender host and file")
    raw_marker = record.get("marker_run")
    marker = None
    if raw_marker is not None:
        plan = _object(raw_marker)
        entry_x = plan.get("entry_x_mm")
        entry_y = plan.get("entry_y_mm")
        retract_z = plan.get("retract_z_mm")
        if not (
            isinstance(entry_x, (int, float))
            and isinstance(entry_y, (int, float))
            and isinstance(retract_z, (int, float))
        ):
            raise ValueError("Submission record is missing the approved marker entry or retract")
        marker = MarkerRun(entry_x, entry_y, retract_z)
    return Attempt(
        request, service, machine, socket, digest, cursor, host, sender, remote_program, marker
    )


def _sync_directory(path: Path) -> None:
    descriptor = open_fd(path, O_RDONLY)
    try:
        fsync(descriptor)
    finally:
        close(descriptor)


def _stage(revision: Path, program: bytes, attempt: Attempt) -> Path:
    directory = _attempt_dir(revision)
    with TemporaryDirectory(prefix=".submission-", dir=revision) as workspace:
        temporary = Path(workspace)
        staged = temporary / "program.nc"
        with staged.open("xb") as stream:
            staged.chmod(0o400)
            stream.write(program)
            stream.flush()
            fsync(stream.fileno())
        _save_json(temporary / "request.json", asdict(attempt))
        try:
            # A concurrent sender can only install a nonempty directory at this path.
            temporary.rename(directory)
        except OSError as error:
            if directory.exists():
                raise ValueError(
                    "This revision already has a submission record; use reconcile"
                ) from error
            raise
        _sync_directory(revision)
    return directory / "program.nc"


def _verify_reply(
    attempt: Attempt, reply: dict[str, object], expected: OperationIdentity | None = None
) -> Submission:
    if sender_service_id(reply) != attempt.service_id:
        return Submission(VerificationOutcome.UNCERTAIN, "Sender service identity changed", attempt)
    operation = _text(reply.get("operation_id"))
    if operation is None and expected is None and reply.get("request_id") is None:
        failure = sender_failure_outcome(reply.get("outcome"))
        if failure is not None:
            default = (
                "Sender rejected the job"
                if failure is VerificationOutcome.REJECTED
                else "Sender could not start the job"
            )
            return Submission(failure, _reason(reply, default), attempt)
    if (
        operation is None
        or reply.get("run_id") != operation
        or reply.get("request_id") != attempt.request_id
        or reply.get("command") != "run"
        or (expected is not None and operation != expected.operation_id)
    ):
        return Submission(
            VerificationOutcome.UNCERTAIN, "Sender reply did not identify this submission", attempt
        )
    identity = OperationIdentity(attempt.service_id, operation, operation)
    verification = verify_part(json.dumps(reply), identity, attempt.marker_run)
    return Submission(verification.outcome, verification.diagnostic, attempt, verification)


def _read_operation(endpoint: SenderEndpoint, current: Submission, directory: Path) -> Submission:
    attempt, verification = current.attempt, current.verification
    assert attempt is not None and verification is not None
    identity = verification.identity
    try:
        reply = endpoint.call("operation", identity.operation_id)
        report = _verify_reply(attempt, reply, identity)
    except (OSError, ValueError) as error:
        return replace(current, outcome=VerificationOutcome.UNCERTAIN, diagnostic=str(error))
    observed = report.verification
    try:
        if report.outcome in (
            VerificationOutcome.COMPLETED,
            VerificationOutcome.FAILED,
            VerificationOutcome.REJECTED,
        ) or (observed is not None and observed.final_work is not None):
            # Keep the identified terminal readback even when it falls short of approval.
            _save_json(directory / _TERMINAL, reply)
    except (OSError, ValueError) as error:
        diagnostic = f"{report.diagnostic}. {error}" if report.diagnostic else str(error)
        return replace(report, outcome=VerificationOutcome.UNCERTAIN, diagnostic=diagnostic)
    return report if observed is not None else replace(report, verification=verification)


def send_part(
    result: CompileResult,
    approval: PartApproval | None,
    endpoint: SenderEndpoint,
    *,
    wait_seconds: float,
) -> Submission:
    if approval is None:
        return Submission(VerificationOutcome.REJECTED, "Approval is missing or no longer matches")
    if not isfinite(wait_seconds) or wait_seconds < 0:
        return Submission(
            VerificationOutcome.REJECTED, "Wait duration must be finite and nonnegative"
        )
    review = approval.reviewed_part
    try:
        if not approval_matches(approval, result, review.machine_id):
            raise ValueError(
                "Approval does not match this revision, target, mode, or artifact bytes"
            )
        if _attempt_dir(review.revision).exists():
            raise ValueError("This revision already has a submission record; use reconcile")
        program = review.program.read_bytes()
        if sha256(program).hexdigest() != review.program_sha256:
            raise ValueError("Program changed after review; compile and review it again")
        remote_program = None
        original_service = None
        if endpoint.ssh is not None:
            original_service = _ready_service(endpoint, review.machine_id)
            remote_program = str(endpoint.ssh.stage(review, program, review.blueprint.read_bytes()))
        attempt = _prepare_attempt(endpoint, approval)
        if original_service is not None and attempt.service_id != original_service:
            raise ValueError("Sender restarted during transfer; check readiness before sending")
        if not approval_matches(approval, result, review.machine_id):
            raise ValueError("An artifact changed before submission; compile and review it again")
        attempt = replace(attempt, remote_program=remote_program)
        staged = _stage(review.revision, program, attempt)
    except (OSError, ValueError) as error:
        return Submission(VerificationOutcome.REJECTED, str(error))

    directory = staged.parent
    report = Submission(VerificationOutcome.UNCERTAIN, attempt=attempt)
    try:
        reply = endpoint.call(
            "run",
            attempt.remote_program or str(staged),
            "--submit",
            "--service-id",
            attempt.service_id,
            "--request-id",
            attempt.request_id,
            *(attempt.marker_run.sender_arguments() if attempt.marker_run else ()),
        )
        report = _verify_reply(attempt, reply)
        if report.verification is not None or report.outcome in (
            VerificationOutcome.FAILED,
            VerificationOutcome.REJECTED,
        ):
            _save_json(directory / _RECEIPT, reply)
    except (OSError, ValueError, KeyboardInterrupt) as error:
        diagnostic = str(error) or "Interrupted during Sender submission"
        return replace(
            report, outcome=VerificationOutcome.UNCERTAIN, diagnostic=f"{diagnostic}; use reconcile"
        )

    if report.outcome is not VerificationOutcome.PENDING or wait_seconds == 0:
        return report
    deadline = monotonic() + wait_seconds
    try:
        while monotonic() < deadline:
            report = _read_operation(endpoint, report, directory)
            if report.outcome is not VerificationOutcome.PENDING:
                return report
            sleep(min(_POLL_SECONDS, max(0, deadline - monotonic())))
    except KeyboardInterrupt:
        pass
    return replace(
        report,
        outcome=VerificationOutcome.UNCERTAIN,
        diagnostic="Sender wait ended before confirmed completion; use reconcile",
    )


def _find_receipt(endpoint: SenderEndpoint, attempt: Attempt) -> dict[str, object]:
    cursor = attempt.event_cursor
    for _ in range(_MAX_EVENT_PAGES):
        reply = endpoint.call("events", "--after", str(cursor))
        if sender_service_id(reply) != attempt.service_id or reply.get("gap") is not False:
            raise ValueError(
                "Sender restarted or its event history expired; inspect the run journal"
            )
        events = reply.get("events")
        if not isinstance(events, list):
            raise ValueError("Sender returned invalid event history")
        for entry in events:
            event = _object(entry)
            payload = _object(event.get("payload"))
            if event.get("type") == "operation" and payload.get("request_id") == attempt.request_id:
                return payload
        after = _count(reply.get("next_after"))
        current = _count(reply.get("current_sequence"))
        if after is None or current is None or after <= cursor or after >= current:
            break
        cursor = after
    raise ValueError(
        "No matching Sender operation was observed; inspect the status and run journal"
    )


def reconcile_part(revision: Path, executable: Path | None = None) -> Submission:
    directory = _attempt_dir(revision)
    try:
        attempt = _read_attempt(directory)
    except (OSError, ValueError, RecursionError) as error:
        return Submission(VerificationOutcome.UNCERTAIN, f"Cannot read submission record: {error}")
    try:
        if attempt.ssh_host is None:
            endpoint = SenderEndpoint(executable or Path("sentinel-sender"), Path(attempt.socket))
        else:
            assert attempt.sender_executable is not None
            recorded = Path(attempt.sender_executable)
            if executable is not None and executable != recorded:
                raise ValueError("Use the Sender executable recorded for this SSH submission")
            endpoint = SenderEndpoint(recorded, Path(attempt.socket), SshSender(attempt.ssh_host))
        terminal = directory / _TERMINAL
        if terminal.exists():
            return _verify_reply(attempt, _read_object(terminal.read_text(encoding="utf-8")))
        receipt = directory / _RECEIPT
        recovered = not receipt.exists()
        if recovered:
            reply = _find_receipt(endpoint, attempt)
        else:
            reply = _read_object(receipt.read_text(encoding="utf-8"))
        report = _verify_reply(attempt, reply)
        if recovered and report.verification is not None:
            try:
                _save_json(receipt, reply)
            except OSError as error:
                logger.warning("Could not save the recovered Sender receipt: %s", error)
        if (
            report.verification is not None
            and report.verification.final_work is None
            and report.outcome in (VerificationOutcome.PENDING, VerificationOutcome.UNCERTAIN)
        ):
            return _read_operation(endpoint, report, directory)
        return report
    except (OSError, ValueError, RecursionError, KeyboardInterrupt) as error:
        return Submission(
            VerificationOutcome.UNCERTAIN, str(error) or "Interrupted while reconciling", attempt
        )
