from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel_live.cli import main
from sentinel_live.commands import MachineCommand, PositionFrame, load_commands, parse_commands
from sentinel_live.submit import SenderEndpoint

MACHINE_ID = "test-plotter"
SERVICE_ID = "sender-instance"
OPERATION_ID = "home-operation"


def _invoke(
    capsys: pytest.CaptureFixture[str], command: str = "home", *options: str, wait: str = "2"
) -> tuple[int, dict[str, object]]:
    code = main(
        [
            "command",
            command,
            *options,
            "--machine-id",
            MACHINE_ID,
            "--socket",
            "/test/control.sock",
            "--wait-seconds",
            wait,
        ]
    )
    output = capsys.readouterr().out
    assert len(output.splitlines()) == 1
    return code, json.loads(output)


@pytest.mark.parametrize(
    "mode",
    ["unknown", "missing", "bad-json", "stale", "busy", "wrong-target", "other-suspension"],
)
def test_rejected_command_sends_no_motion_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    calls: list[str] = []

    def reply(_endpoint: SenderEndpoint, command: str, *_arguments: str) -> dict[str, object]:
        calls.append(command)
        assert command == "status"
        if mode == "bad-json":
            raise ValueError("Sender returned no valid JSON reply")
        if mode == "missing":
            return {}
        return {
            "schema_version": 1,
            "service_id": SERVICE_ID,
            "outcome": "completed",
            "state": {
                "machine_id": "another" if mode == "wrong-target" else MACHINE_ID,
                "connection": "suspended" if mode == "other-suspension" else "ready",
                "connection_reason": "status response timeout",
                "controller": {
                    "fresh": mode != "stale",
                    "state": {"busy": "Run", "other-suspension": "Alarm"}.get(mode, "Idle"),
                },
            },
        }

    monkeypatch.setattr(SenderEndpoint, "call", reply)
    code, report = _invoke(capsys, command="unlock" if mode == "unknown" else "home")
    assert code == 1
    assert report["outcome"] == "rejected"
    assert report["request_id"] is None
    assert calls == ([] if mode == "unknown" else ["status"])


@pytest.mark.parametrize(
    ("mode", "expected", "exit_code"),
    [
        ("idle", "completed", 0),
        ("alarm", "completed", 0),
        ("rejected", "rejected", 1),
        ("pending", "pending", 4),
        ("zero-pending", "pending", 4),
        ("missing-reference", "uncertain", 1),
        ("wrong-reply", "uncertain", 1),
        ("lost", "uncertain", 1),
    ],
)
def test_command_sends_once_and_verifies_correlated_terminal_evidence(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    expected: str,
    exit_code: int,
) -> None:
    calls: list[str] = []
    request_id: str | None = None
    requested = "zero" if mode == "zero-pending" else "home"

    def reply(endpoint: SenderEndpoint, command: str, *arguments: str) -> dict[str, object]:
        nonlocal request_id
        calls.append(command)
        assert endpoint.socket == Path("/test/control.sock")
        service: dict[str, object] = {"schema_version": 1, "service_id": SERVICE_ID}
        if command == "status":
            return {
                **service,
                "outcome": "completed",
                "state": {
                    "machine_id": MACHINE_ID,
                    "connection": "suspended" if mode == "alarm" else "ready",
                    "connection_reason": "controller alarm" if mode == "alarm" else "",
                    "controller": {"fresh": True, "state": "Alarm" if mode == "alarm" else "Idle"},
                },
            }
        if command == requested:
            request_id = arguments[-1]
            axis = ("z",) if requested == "zero" else ()
            assert arguments == (
                *axis,
                "--submit",
                "--service-id",
                SERVICE_ID,
                "--request-id",
                request_id,
            )
            if mode == "lost":
                raise ValueError("Lost command reply")
            if mode == "rejected":
                return {**service, "outcome": "rejected", "reason": "machine is busy"}
            return {
                **service,
                "command": requested,
                "request_id": request_id,
                "operation_id": OPERATION_ID,
                "outcome": "accepted",
                "run_id": "previous-part-run",
            }
        assert command == "operation"
        assert arguments == (OPERATION_ID,)
        return {
            **service,
            "command": "home",
            "request_id": "different-request" if mode == "wrong-reply" else request_id,
            "operation_id": OPERATION_ID,
            "outcome": "completed",
            "run_id": "previous-part-run",
            "state_after": {
                "machine_id": MACHINE_ID,
                "controller": {"fresh": True, "state": "Idle"},
                "alarm": None,
                "machine_reference": mode != "missing-reference",
                "position": {"machine": {"x_mm": 0, "y_mm": 0, "z_mm": 0}},
            },
        }

    monkeypatch.setattr(SenderEndpoint, "call", reply)
    options = ("--axis", "z") if requested == "zero" else ()
    code, result = _invoke(capsys, requested, *options, wait="0" if expected == "pending" else "2")
    assert (result["outcome"], code) == (expected, exit_code)
    assert result["request_id"] == request_id and request_id
    expected_calls = ["status", requested]
    if mode not in ("lost", "rejected") and expected != "pending":
        expected_calls.append("operation")
    assert calls == expected_calls
    if expected == "completed":
        assert result == {
            "step": "command",
            "command": "home",
            "machine_id": MACHINE_ID,
            "outcome": "completed",
            "service_id": SERVICE_ID,
            "request_id": request_id,
            "operation_id": OPERATION_ID,
            "controller_state": "Idle",
            "alarm": None,
        }


def test_packaged_list_pins_command_and_validates_sender_verb() -> None:
    assert load_commands().commands == (
        MachineCommand("home", ("Idle", "Alarm"), "Idle", True),
        MachineCommand(
            "jog",
            ("Idle",),
            "Idle",
            True,
            axes=("x", "y", "z"),
            requires_distance=True,
            keep_connection=True,
            requires_verified_jog_envelope=True,
            result_position=PositionFrame.MACHINE,
        ),
        MachineCommand(
            "zero",
            ("Idle",),
            "Idle",
            False,
            axes=("x", "y", "z", "all"),
            result_position=PositionFrame.WORK,
        ),
        MachineCommand(
            "work-xy",
            ("Idle",),
            "Idle",
            True,
            requires_verified_jog_envelope=True,
            accepts_work_xy=True,
        ),
    )
    with pytest.raises(ValueError, match="valid Sender verb"):
        parse_commands(
            '[[command]]\nname="--help"\nallowed_from=["Idle"]\n'
            'expected_state="Idle"\nrequires_machine_reference=true\n'
        )


@pytest.mark.parametrize(
    ("command", "options", "wait"),
    [
        ("home", ("--axis", "z"), "2"),
        ("jog", ("--axis", "all", "--distance-mm", "1"), "2"),
        ("jog", ("--axis", "z"), "2"),
        ("jog", ("--axis", "z", "--distance-mm", "0"), "2"),
        ("jog", ("--axis", "z", "--distance-mm", "nan"), "2"),
        ("jog", ("--axis", "z", "--distance-mm", "1"), "0"),
        ("zero", (), "2"),
        ("zero", ("--axis", "a"), "2"),
        ("zero", ("--axis", "all", "--distance-mm", "1"), "2"),
    ],
)
def test_unsupported_arguments_are_rejected_before_contacting_sender(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    options: tuple[str, ...],
    wait: str,
) -> None:
    def unexpected_call(_endpoint: SenderEndpoint, *_arguments: str) -> dict[str, object]:
        pytest.fail("Invalid arguments reached Sender")

    monkeypatch.setattr(SenderEndpoint, "call", unexpected_call)
    code, report = _invoke(capsys, command, *options, wait=wait)
    assert code == 1
    assert report["outcome"] == "rejected"
    assert report["request_id"] is None


@pytest.mark.parametrize(
    ("mode", "outcome"),
    [
        ("valid", "completed"),
        ("stale", "rejected"),
        ("wrong-machine", "rejected"),
        ("unhomed", "rejected"),
        ("unverified-envelope", "rejected"),
        ("sender-rejected", "rejected"),
        ("wrong-machine-result", "uncertain"),
        ("wrong-command-result", "uncertain"),
        ("stale-result", "uncertain"),
        ("invalid-position", "uncertain"),
        ("interrupted", "uncertain"),
    ],
)
def test_jog_checks_evidence_and_keeps_one_sender_call_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str, outcome: str
) -> None:
    calls: list[str] = []
    request_id: str | None = None

    def reply(
        _endpoint: SenderEndpoint,
        command: str,
        *arguments: str,
        timeout_seconds: float | None = None,
    ) -> dict[str, object]:
        nonlocal request_id
        calls.append(command)
        service: dict[str, object] = {"schema_version": 1, "service_id": SERVICE_ID}
        state: dict[str, object] = {
            "machine_id": MACHINE_ID,
            "connection": "ready",
            "controller": {"fresh": True, "state": "Idle"},
            "alarm": None,
            "machine_reference": True,
            "verified_jog_envelope": True,
            "position": {"machine": {"x_mm": 1, "y_mm": 2, "z_mm": -6}},
        }
        if command == "status":
            assert timeout_seconds is None
            state.update(
                {
                    "machine_id": "other" if mode == "wrong-machine" else MACHINE_ID,
                    "controller": {"fresh": mode != "stale", "state": "Idle"},
                    "machine_reference": mode != "unhomed",
                    "verified_jog_envelope": mode != "unverified-envelope",
                }
            )
            return {**service, "outcome": "completed", "state": state}
        assert command == "jog"
        request_id = arguments[-1]
        assert arguments == ("z", "-6.0", "--service-id", SERVICE_ID, "--request-id", request_id)
        assert timeout_seconds == 2
        if mode == "interrupted":
            raise ValueError("Sender connection lost")
        if mode == "sender-rejected":
            return {**service, "outcome": "rejected", "reason": "jog exceeds travel bounds"}
        if mode == "wrong-machine-result":
            state["machine_id"] = "other"
        if mode == "stale-result":
            state["controller"] = {"fresh": False, "state": "Idle"}
        if mode == "invalid-position":
            state["position"] = {"machine": {"x_mm": 0, "y_mm": 0, "z_mm": True}}
        return {
            **service,
            "command": "zero" if mode == "wrong-command-result" else "jog",
            "request_id": request_id,
            "operation_id": "jog-operation",
            "outcome": "completed",
            "state_after": state,
        }

    monkeypatch.setattr(SenderEndpoint, "call", reply)
    code, report = _invoke(capsys, "jog", "--axis", "z", "--distance-mm", "-6")
    assert (report["outcome"], code) == (outcome, int(outcome != "completed"))
    if mode in ("stale", "wrong-machine", "unhomed", "unverified-envelope"):
        assert calls == ["status"] and report["request_id"] is None
    else:
        assert calls == ["status", "jog"] and report["request_id"] == request_id
    if mode == "valid":
        assert report == {
            "step": "command",
            "command": "jog",
            "machine_id": MACHINE_ID,
            "outcome": "completed",
            "service_id": SERVICE_ID,
            "request_id": request_id,
            "operation_id": "jog-operation",
            "controller_state": "Idle",
            "alarm": None,
            "axis": "z",
            "distance_mm": -6.0,
            "machine_position_mm": {"x": 1.0, "y": 2.0, "z": -6.0},
        }
    else:
        assert "machine_position_mm" not in report
