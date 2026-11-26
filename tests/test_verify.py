from __future__ import annotations

import json
from copy import deepcopy

import pytest

from sentinel_live.approval import MarkerRun
from sentinel_live.commands import load_commands, parse_commands
from sentinel_live.verify import (
    OperationIdentity,
    VerificationOutcome,
    command_allowed,
    verify_command,
    verify_part,
)

JOB = {
    "schema_version": 1,
    "service_id": "service",
    "operation_id": "operation",
    "run_id": "job",
    "outcome": "completed",
    "state_after": {
        "controller": {"state": "Idle", "fresh": True},
        "alarm": None,
        "job": {
            "state": "completed",
            "run_id": "job",
            "total_lines": 1,
            "progress": {"transmitted": 1, "accepted": 1, "completed": 1, "source_line": 3},
        },
    },
}
IDENTITY = OperationIdentity("service", "operation", "job")


def test_verified_count_excludes_comment_and_blank_source_lines() -> None:
    result = verify_part(json.dumps(JOB), IDENTITY)
    assert result.outcome is VerificationOutcome.COMPLETED
    assert result.result_line() == (
        '{"step":"verify","outcome":"completed","operation_id":"operation","run_id":"job",'
        '"expected_lines":1,"completed_lines":1,"controller_state":"Idle","alarm":null}'
    )


@pytest.mark.parametrize(
    ("keys", "value"),
    [
        (("service_id",), "restarted"),
        (("operation_id",), "other-operation"),
        (("state_after", "job", "run_id"), "other-job"),
        (("state_after", "job", "progress", "completed"), 0),
        (("state_after", "job", "progress", "accepted"), True),
        (("state_after", "controller", "fresh"), False),
        (("state_after", "controller", "state"), "Run"),
        (("state_after", "alarm"), 2),
        (("state_after", "controller"), None),
    ],
)
def test_incomplete_evidence_is_uncertain(keys: tuple[str, ...], value: object) -> None:
    reply = deepcopy(JOB)
    current = reply
    for key in keys[:-1]:
        current = current[key]
    current[keys[-1]] = value
    assert verify_part(json.dumps(reply), IDENTITY).outcome is VerificationOutcome.UNCERTAIN


def test_pending_and_broken_replies_are_distinct() -> None:
    reply = {**JOB, "outcome": "accepted"}
    assert verify_part(json.dumps(reply), IDENTITY).outcome is VerificationOutcome.PENDING
    assert verify_part("bad JSON", IDENTITY).outcome is VerificationOutcome.UNCERTAIN


def test_marker_requires_matching_plan_and_raised_return() -> None:
    marker = MarkerRun(8, 9, 10)
    details = {
        "managed": "marker",
        "entry_work": {"x_mm": 8, "y_mm": 9, "z_mm": 0},
        "retract_z_mm": 10,
        "final_work": {"x_mm": 0, "y_mm": 0, "z_mm": 11},
    }
    reply = {**JOB, "details": details}
    result = verify_part(json.dumps(reply), IDENTITY, marker)
    assert result.outcome is VerificationOutcome.COMPLETED
    assert result.raised_return_fields() == {"final_work_mm": {"x": 0, "y": 0, "z": 11}}
    assert verify_part(json.dumps(reply), IDENTITY).outcome is VerificationOutcome.UNCERTAIN
    assert verify_part(json.dumps(JOB), IDENTITY, marker).outcome is VerificationOutcome.UNCERTAIN

    incomplete = (
        {"managed": "carve"},
        {"entry_work": {"x_mm": 7, "y_mm": 9}},
        {"retract_z_mm": 9},
        {"final_work": None},
        {"final_work": {"x_mm": 0, "y_mm": 0, "z_mm": float("inf")}},
    )
    for changed in incomplete:
        changed_reply = {**reply, "details": {**details, **changed}}
        result = verify_part(json.dumps(changed_reply), IDENTITY, marker)
        assert result.outcome is VerificationOutcome.UNCERTAIN
        assert not result.raised_return_fields()

    for x, z, diagnostic in (
        (1, 10, "outside work XY zero tolerance"),
        (0, 9.999, "work Z 9.999 mm, below the approved 10 mm"),
    ):
        final = {"x_mm": x, "y_mm": 0, "z_mm": z}
        reply_with_return = {**reply, "details": {**details, "final_work": final}}
        result = verify_part(json.dumps(reply_with_return), IDENTITY, marker)
        assert result.outcome is VerificationOutcome.UNCERTAIN
        assert result.raised_return_fields() == {"final_work_mm": {"x": x, "y": 0, "z": z}}
        assert diagnostic in result.diagnostic


def test_home_requires_matching_ready_status_and_verified_reference() -> None:
    command = load_commands().find("home")
    assert command is not None
    assert command.allowed_from == ("Idle", "Alarm")
    status = {
        "schema_version": 1,
        "service_id": "service",
        "outcome": "completed",
        "state": {"connection": "ready", "controller": {"state": "Alarm", "fresh": True}},
    }
    assert command_allowed(command, json.dumps(status), "service")
    status["state"]["controller"]["fresh"] = False
    assert not command_allowed(command, json.dumps(status), "service")
    reply = {
        "schema_version": 1,
        "service_id": "service",
        "operation_id": "operation",
        "command": "home",
        "outcome": "completed",
        "state_after": {
            "controller": {"state": "Idle", "fresh": True},
            "alarm": None,
            "machine_reference": True,
            "position": {"machine": {"x_mm": 1, "y_mm": 2, "z_mm": 3}},
        },
    }
    identity = OperationIdentity("service", "operation")
    assert (
        verify_command(json.dumps(reply), identity, command).outcome
        is VerificationOutcome.COMPLETED
    )
    reply["state_after"]["machine_reference"] = False
    assert (
        verify_command(json.dumps(reply), identity, command).outcome
        is VerificationOutcome.UNCERTAIN
    )
    reply["outcome"] = "rejected"
    assert (
        verify_command(json.dumps(reply), identity, command).outcome is VerificationOutcome.REJECTED
    )


def test_command_list_rejects_missing_state() -> None:
    with pytest.raises(ValueError, match="allowed states"):
        parse_commands(
            '[[command]]\nname="home"\nexpected_state="Idle"\n'
            "allowed_from=[]\nrequires_machine_reference=true\n"
        )
