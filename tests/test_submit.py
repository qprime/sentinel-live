from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Barrier

import pytest

from sentinel_live.approval import PartApproval, prepare_review
from sentinel_live.cli import main
from sentinel_live.compile import CompileOutcome, CompileResult
from sentinel_live.modes import PartMode
from sentinel_live.pen_review import read_pen_review
from sentinel_live.revision import load_compile, record_compile
from sentinel_live.submit import SenderEndpoint, send_part

PROGRAM = b"; only one sendable block\n\nG1 X2 F100\n"
SENDER = """
import json
import sys
import time
from pathlib import Path

root = Path(__file__).parent
command, *args = sys.argv[4:]
mode = (root / "mode").read_text()
with (root / "calls").open("a") as log:
    log.write(command + "\\n")

service = {"schema_version": 1, "service_id": "sender-test"}
state = {"machine_id": "plotter", "connection": "ready", "alarm": None,
         "controller": {"state": "Idle", "fresh": mode != "stale"}}
receipt = root / "accepted.json"

if command == "status":
    if mode == "wrong-machine":
        state["machine_id"] = "different-plotter"
    result = dict(service, outcome="completed", state=state)
elif command == "run":
    assert args[args.index("--service-id") + 1] == service["service_id"]
    assert "--submit" in args
    (root / "staged").write_bytes(Path(args[0]).read_bytes())
    result = dict(service, command="run", outcome="accepted",
                  operation_id="op-1", run_id="op-1",
                  request_id=args[args.index("--request-id") + 1])
    receipt.write_text(json.dumps(result))
    if mode == "lost":
        sys.exit(4)
    if mode == "timeout":
        time.sleep(5)
elif command == "operation":
    assert args == ["op-1"]
    result = json.loads(receipt.read_text())
    result["outcome"] = "completed"
    result["state_after"] = dict(state, job={"run_id": "op-1", "state": "completed",
                                     "total_lines": 1,
                                     "progress": {"transmitted": 1, "accepted": 1, "completed": 1}})
    if mode == "incomplete":
        result["state_after"]["job"]["progress"]["completed"] = 0
elif command == "events":
    result = dict(service, outcome="completed", gap=False, current_sequence=19, next_after=19,
                  events=[])
    if receipt.exists():
        assert args == ["--after", "19"]
        result.update(current_sequence=20, next_after=20,
                      events=[{"type": "operation", "payload": json.loads(receipt.read_text())}])
        if mode == "restarted":
            result["service_id"] = "sender-restarted"
else:
    raise AssertionError(command)
print(json.dumps(result))
"""


def _revision(tmp_path: Path, case: str = "ready") -> Path:
    revision = tmp_path / case
    output = revision / "output"
    output.mkdir(parents=True)
    program = output / "part.nc"
    preview = output / "part.svg"
    program.write_bytes(PROGRAM)
    preview.write_text("<svg/>")
    if case == "failed":
        result = CompileResult(CompileOutcome.DESIGN_REJECTED, output, diagnostic="design rejected")
    else:
        programs = (program,)
        if case == "multi":
            second = output / "second.nc"
            second.write_bytes(PROGRAM)
            programs += (second,)
        result = CompileResult(
            CompileOutcome.READY, output, programs, (preview,), machine_id="plotter"
        )
    record_compile(result)
    return revision


@pytest.fixture
def sender(tmp_path: Path) -> Path:
    executable = tmp_path / "fake-sender"
    executable.write_text(f"#!{sys.executable}\n" + SENDER)
    executable.chmod(0o700)
    (tmp_path / "mode").write_text("normal")
    return executable


def _call(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, dict[str, object]]:
    code = main(list(arguments))
    output = capsys.readouterr()
    assert len(output.out.splitlines()) == 1
    return code, json.loads(output.out)


def _approval(revision: Path, capsys: pytest.CaptureFixture[str]) -> str:
    code, reply = _call(capsys, "review", str(revision), "--machine-id", "plotter")
    assert code == 0
    assert reply["blueprint"] == str(revision / "output/part.svg")
    return str(reply["approval_id"])


def _send(revision: Path, sender: Path, approval: str | None = None) -> list[str]:
    command = [
        "send",
        str(revision),
        "--machine-id",
        "plotter",
        "--sender",
        str(sender),
        "--socket",
        str(sender.parent / "socket"),
        "--wait-seconds",
        "2",
    ]
    if approval is not None:
        command.extend(["--approve", approval])
    return command


def _calls(sender: Path) -> list[str]:
    log = sender.parent / "calls"
    return log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize(
    "change",
    ["record", "missing", "unsupported", "mismatch", "legacy", "target", "nc", "svg", "entry"],
)
def test_invalid_pen_approval_makes_no_sender_calls(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    output = tmp_path / "pen-job" / "output"
    output.mkdir(parents=True)
    program, svg, record = (output / f"part.plot.{suffix}" for suffix in ("nc", "svg", "json"))
    program.write_bytes(PROGRAM)
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<g transform="translate(0,20) scale(1,-1)" stroke-width="0.5">'
        '<polyline points="1,2 2,2"/></g></svg>'
    )
    fields = {
        "schema_version": 1,
        "machine_profile": "plotter-model",
        "program": program.name,
        "preview": svg.name,
        "tool_id": "fine",
        "tool_name": "Fine pen",
        "mark_width_mm": 0.5,
        "entry_xy_mm": [1, 2],
        "start_z_mm": 0,
        "clearance_mm": 5,
        "work_coordinate_system": "G54",
        "spindle": "off",
    }
    record.write_text(json.dumps(fields))
    pen = read_pen_review(program, svg, machine_profile="plotter-model", tool_id="fine")
    result = CompileResult(
        CompileOutcome.READY,
        output,
        (program,),
        (svg,),
        mode=PartMode.PLOT,
        machine_profile="plotter-model",
        pen_review=pen,
    )
    revision = output.parent
    record_compile(replace(result, pen_review=None) if change == "legacy" else result)
    if change == "legacy":
        record.unlink()
        code, _ = _call(capsys, "review", str(revision), "--machine-id", "plotter")
        assert code == 1
        approval = "previously-approved-fixed-height"
    else:
        code, review = _call(capsys, "review", str(revision), "--machine-id", "plotter")
        assert code == 0 and review["pen_review"] == pen.fields()
        approval = str(review["approval_id"])

    command = _send(revision, sender, approval)
    if change == "missing":
        record.unlink()
    if change == "target":
        command[command.index("--machine-id") + 1] = "other-plotter"
    if change == "nc":
        program.write_bytes(b"G1 X3\n")
    if change == "svg":
        svg.write_text("<svg id='changed'/>")
    if change in ("record", "unsupported", "mismatch", "entry"):
        if change == "unsupported":
            fields["schema_version"] = 2
        elif change == "mismatch":
            fields["tool_id"] = "other-pen"
        elif change == "entry":
            fields["entry_xy_mm"] = [1, 3]
        # A byte-level change also invalidates approval when reviewed values stay the same.
        record.write_text(json.dumps(fields, indent=2))
        if change in ("record", "entry"):
            compile_record = revision / "compile.json"
            metadata = json.loads(compile_record.read_text())
            metadata["pen_review_sha256"] = sha256(record.read_bytes()).hexdigest()
            compile_record.write_text(json.dumps(metadata))
    if change == "entry":
        assert _call(capsys, "review", str(revision), "--machine-id", "plotter")[0] == 1
    code, reply = _call(capsys, *command)
    assert code == 1 and reply["outcome"] == "rejected"
    assert _calls(sender) == []


def test_approved_revision_stages_exact_bytes_and_runs_once(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    revision = _revision(tmp_path)
    approval = _approval(revision, capsys)
    command = _send(revision, sender, approval)
    code, reply = _call(capsys, *command)
    assert code == 0
    assert reply == {
        "step": "send",
        "revision": str(revision),
        "outcome": "completed",
        "machine_id": "plotter",
        "service_id": "sender-test",
        "request_id": approval,
        "operation_id": "op-1",
        "run_id": "op-1",
        "expected_lines": 1,
        "completed_lines": 1,
        "controller_state": "Idle",
        "alarm": None,
    }
    assert (sender.parent / "staged").read_bytes() == PROGRAM
    staged = revision / "submission/program.nc"
    assert staged.stat().st_mode & 0o777 == 0o400
    assert staged.parent.stat().st_mode & 0o777 == 0o700
    assert _call(capsys, *command)[1]["outcome"] == "rejected"
    assert _call(capsys, "reconcile", str(revision), "--sender", str(sender))[1] == {
        **reply,
        "step": "reconcile",
    }
    assert _calls(sender) == ["status", "events", "run", "operation"]


@pytest.mark.parametrize(
    "case", ["declined", "revised", "program-changed", "blueprint-changed", "failed", "multi"]
)
def test_invalid_approval_or_compile_never_invokes_sender(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    revision = _revision(tmp_path)
    approval = _approval(revision, capsys)
    args = _send(revision, sender, None if case == "declined" else approval)
    if case in ("revised", "failed", "multi"):
        args = _send(_revision(tmp_path, case), sender, approval)
    if case in ("program-changed", "blueprint-changed"):
        name = "part.nc" if case == "program-changed" else "part.svg"
        (revision / "output" / name).write_text("changed")
    code, reply = _call(capsys, *args)
    assert code == 1
    assert reply["outcome"] == "rejected"
    assert _calls(sender) == []


@pytest.mark.parametrize("mode", ["stale", "wrong-machine"])
def test_bad_sender_readiness_never_calls_run(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    revision = _revision(tmp_path)
    (tmp_path / "mode").write_text(mode)
    assert (
        _call(capsys, *_send(revision, sender, _approval(revision, capsys)))[1]["outcome"]
        == "rejected"
    )
    assert _calls(sender) == ["status"]
    assert not (revision / "submission").exists()


@pytest.mark.parametrize("mode", ["lost", "timeout"])
def test_lost_reply_reconciles_by_request_id_without_another_run(
    tmp_path: Path,
    sender: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    monkeypatch.setattr("sentinel_live.submit._IPC_TIMEOUT_SECONDS", 0.6)
    revision = _revision(tmp_path)
    (tmp_path / "mode").write_text(mode)
    approval = _approval(revision, capsys)
    code, reply = _call(capsys, *_send(revision, sender, approval))
    assert code == 1
    assert reply["outcome"] == "uncertain"
    assert reply["request_id"] == approval
    assert reply["operation_id"] is None
    assert _call(capsys, *_send(revision, sender, approval))[1]["outcome"] == "rejected"
    terminal = _call(capsys, "reconcile", str(revision), "--sender", str(sender))[1]
    assert terminal["outcome"] == "completed"
    assert terminal["run_id"] == "op-1"
    recovered = json.loads((revision / "submission/receipt.json").read_text())
    assert recovered["operation_id"] == "op-1"
    assert _calls(sender) == ["status", "events", "run", "events", "operation"]


def test_restart_after_lost_reply_preserves_uncertainty(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    revision = _revision(tmp_path)
    approval = _approval(revision, capsys)
    (tmp_path / "mode").write_text("lost")
    assert _call(capsys, *_send(revision, sender, approval))[1]["outcome"] == "uncertain"
    (tmp_path / "mode").write_text("restarted")
    result = _call(capsys, "reconcile", str(revision), "--sender", str(sender))[1]
    assert result["outcome"] == "uncertain"
    assert result["request_id"] == approval
    assert _calls(sender) == ["status", "events", "run", "events"]


def test_incomplete_terminal_reply_keeps_operation_id(
    tmp_path: Path, sender: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    revision = _revision(tmp_path)
    (tmp_path / "mode").write_text("incomplete")
    _, reply = _call(capsys, *_send(revision, sender, _approval(revision, capsys)))
    assert reply["outcome"] == "uncertain"
    assert reply["operation_id"] == "op-1"
    (tmp_path / "mode").write_text("normal")
    reply = _call(capsys, "reconcile", str(revision), "--sender", str(sender))[1]
    assert reply["outcome"] == "completed"
    assert _calls(sender).count("run") == 1


def test_concurrent_sends_claim_one_submission(
    tmp_path: Path, sender: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revision = _revision(tmp_path)
    result = load_compile(revision)
    approval = PartApproval(prepare_review(result, "plotter"))
    endpoint = SenderEndpoint(sender, sender.parent / "socket")
    ready = Barrier(2)
    call = SenderEndpoint.call

    def align_before_staging(self: SenderEndpoint, *args: str) -> dict[str, object]:
        reply = call(self, *args)
        if args[0] == "events":
            ready.wait(timeout=5)
        return reply

    monkeypatch.setattr(SenderEndpoint, "call", align_before_staging)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(send_part, result, approval, endpoint, wait_seconds=2)
        second = executor.submit(send_part, result, approval, endpoint, wait_seconds=2)
        assert {first.result().outcome, second.result().outcome} == {"completed", "rejected"}
    assert _calls(sender).count("run") == 1
