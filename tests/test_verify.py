from __future__ import annotations

import json
from copy import deepcopy

import pytest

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
