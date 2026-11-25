from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel_live.cli import main
from sentinel_live.commands import MachineCommand, load_commands, parse_commands
from sentinel_live.submit import SenderEndpoint

MACHINE_ID = "test-plotter"
SERVICE_ID = "sender-instance"
OPERATION_ID = "home-operation"


def _invoke(
    capsys: pytest.CaptureFixture[str], command: str = "home", *, wait: str = "2"
) -> tuple[int, dict[str, object]]:
    code = main(
        [
            "command",
            command,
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
        if command == "home":
            request_id = arguments[-1]
            assert arguments == ("--submit", "--service-id", SERVICE_ID, "--request-id", request_id)
            if mode == "lost":
                raise ValueError("Lost command reply")
            if mode == "rejected":
                return {**service, "outcome": "rejected", "reason": "machine is busy"}
            return {
                **service,
                "command": "home",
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
                "controller": {"fresh": True, "state": "Idle"},
                "alarm": None,
                "machine_reference": mode != "missing-reference",
                "position": {"machine": {"x_mm": 0, "y_mm": 0, "z_mm": 0}},
            },
        }

    monkeypatch.setattr(SenderEndpoint, "call", reply)
    code, result = _invoke(capsys, wait="0" if mode == "pending" else "2")
    assert (result["outcome"], code) == (expected, exit_code)
    assert result["request_id"] == request_id and request_id
    expected_calls = ["status", "home"]
    if mode not in ("lost", "pending", "rejected"):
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
    assert load_commands().commands == (MachineCommand("home", ("Idle", "Alarm"), "Idle", True),)
    with pytest.raises(ValueError, match="valid Sender verb"):
        parse_commands(
            '[[command]]\nname="--help"\nallowed_from=["Idle"]\n'
            'expected_state="Idle"\nrequires_machine_reference=true\n'
        )
