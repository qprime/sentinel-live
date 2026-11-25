from __future__ import annotations

import json
import os
import re
import select
import subprocess
import tty
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from sentinel_live.cli import main
from sentinel_live.submit import SenderEndpoint

PML = """
Sheet: {width: 40mm, height: 40mm, thickness: 10mm, margin: 1mm}
children:
- Rect:
    id: rectangle
    at: {x: 10mm, y: 10mm, width: 6mm, height: 4mm}
"""
MACHINE_ID = "live-test-plotter"
SETTINGS = (
    "$0=10\n$1=25\n$2=0\n$3=0\n$4=0\n$5=0\n$6=0\n$10=1\n$11=0.01\n$12=0.002\n$13=0\n$20=0\n$21=1\n$22=1\n$23=3\n"
    "$24=25.0\n$25=500.0\n$26=250\n$27=2.0\n$30=10000\n$31=0\n$32=0\n"
    "$100=100.0\n$101=100.0\n$102=100.0\n$110=1500.0\n$111=1500.0\n$112=500.0\n"
    "$120=10.0\n$121=10.0\n$122=10.0\n$130=400.0\n$131=400.0\n$132=80.0\n"
)


class FakeGrbl:
    """A serial fixture for Sender's process tests, backed only by a new pseudo-terminal."""

    def __init__(self, master: int, start: tuple[float, float]) -> None:
        self.master = master
        self.stop = Event()
        self.x, self.y = start
        self.program: list[str] = []

    def run(self) -> None:
        line = bytearray()
        while not self.stop.is_set():
            readable, _, _ = select.select([self.master], [], [], 0.02)
            if not readable:
                continue
            for byte in os.read(self.master, 4096):
                if byte == ord("?"):
                    self.reply(f"<Idle|MPos:{self.x},{self.y},-5|WCO:0,0,-5>\n")
                elif byte == 0x18:
                    self.reply("Grbl 1.1h ['$' for help]\n")
                elif byte == ord("\n"):
                    self.execute(line.decode("ascii").rstrip("\r"))
                    line.clear()
                else:
                    line.append(byte)

    def reply(self, message: str) -> None:
        os.write(self.master, message.replace("\n", "\r\n").encode("ascii"))

    def execute(self, line: str) -> None:
        responses = {
            "$I": "[VER:1.1h.20190825:]\n[OPT:V,15,128]\n",
            "$$": SETTINGS,
            "$G": "[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F10 S0]\n",
            "$#": "[TLO:0.000]\n",
            "$H": "",
        }
        if line in responses:
            self.reply(responses[line] + "ok\n")
        elif line and not line.startswith("$"):
            self.program.append(line)
            match = re.fullmatch(r"G1X(-?[\d.]+)Y(-?[\d.]+)", line)
            if match is not None:
                self.x, self.y = map(float, match.groups())
            self.reply("ok\n")
        elif line:
            self.reply("error:20\n")


def _live(capsys: pytest.CaptureFixture[str], *args: str, code: int = 0) -> dict[str, object]:
    returned = main(list(args))
    output = capsys.readouterr()
    assert returned == code, (output.out, output.err)
    return json.loads(output.out)


def _wait_ready(endpoint: SenderEndpoint) -> None:
    deadline = monotonic() + 8
    while monotonic() < deadline:
        reply = endpoint.call("status")
        state = reply.get("state")
        if (
            isinstance(state, dict)
            and state.get("connection") == "ready"
            and state.get("report_units") == "mm"
        ):
            return
        sleep(0.05)
    pytest.fail("Sender never became ready on the isolated pseudo-terminal")


def test_real_sender_submits_once_and_recovers_lost_reply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sender_build = os.environ.get("SENTINEL_SENDER_BUILD")
    mill_ui = os.environ.get("SENTINEL_MILL_UI")
    mill_python = os.environ.get("SENTINEL_MILL_UI_PYTHON")
    if sender_build is None or mill_ui is None or mill_python is None:
        pytest.skip("Set SENTINEL_SENDER_BUILD, SENTINEL_MILL_UI and SENTINEL_MILL_UI_PYTHON")

    build = Path(sender_build).resolve()
    sender = build / "cli/sentinel-sender"
    service = build / "service/sentinel-service"
    source = tmp_path / "rectangle.pml.yml"
    source.write_text(PML, encoding="utf-8")
    compile_args = [
        "compile",
        str(source),
        "--mill-ui",
        mill_ui,
        "--python",
        mill_python,
        "--jobs",
        str(tmp_path / "jobs"),
        "--plot",
        "--machine",
        "genmitsu_4040_pro",
    ]
    first = _live(capsys, *compile_args)
    programs = first["programs"]
    assert isinstance(programs, list) and len(programs) == 1
    program = Path(programs[0]).read_bytes()
    lines = program.decode("ascii").splitlines()
    start = next(line for line in lines if line.startswith("G1 X"))
    start_x, start_y = map(float, (word[1:] for word in start.split()[1:]))
    expected = [line.replace(" ", "") for line in lines]

    with TemporaryDirectory(prefix="sentinel-live-grbl-") as directory:
        root = Path(directory)
        master, slave = os.openpty()
        tty.setraw(slave)
        grbl = FakeGrbl(master, (start_x, start_y))
        worker = Thread(target=grbl.run)
        worker.start()
        try:
            (root / "machine.toml").write_text(
                f"[machine]\nid='{MACHINE_ID}'\nname='Live simulated plotter'\n"
                f"controller='grbl'\nport='{os.ttyname(slave)}'\n"
                "[envelope]\nverified=true\nx_min=0\nx_max=40\ny_min=0\ny_max=40\n"
                "z_min=-20\nz_max=0\n",
                encoding="utf-8",
            )
            config = root / "service.toml"
            config.write_text(
                "[job]\nmachine_profile='machine.toml'\njournal_root='runs'\ncheckpoint_seconds=0\n",
                encoding="utf-8",
            )
            endpoint = SenderEndpoint(sender, root / "control.sock")
            with (
                (root / "service.log").open("wb") as log,
                subprocess.Popen(
                    [service, "--socket", endpoint.socket, "--config", config],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                ) as daemon,
            ):
                try:
                    _wait_ready(endpoint)
                    settings = endpoint.call("settings")
                    assert settings["outcome"] == "completed", settings
                    assert settings["details"]["settings"]["130"] == "400.0"
                    assert endpoint.call("home")["outcome"] == "completed"
                    assert not grbl.program
                    send_options = [
                        "--machine-id",
                        MACHINE_ID,
                        "--sender",
                        str(sender),
                        "--socket",
                        str(endpoint.socket),
                    ]
                    revision = str(first["revision"])
                    review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
                    assert (
                        _live(capsys, "send", revision, *send_options, code=1)["outcome"]
                        == "rejected"
                    )
                    assert not grbl.program
                    result = _live(
                        capsys,
                        "send",
                        revision,
                        *send_options,
                        "--approve",
                        str(review["approval_id"]),
                    )
                    assert result["outcome"] == "completed"
                    assert result["completed_lines"] == len(expected)
                    assert grbl.program == expected
                    assert (
                        root / "runs" / str(result["run_id"]) / "program.nc"
                    ).read_bytes() == program

                    second = _live(capsys, *compile_args)
                    revision = str(second["revision"])
                    review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
                    call = SenderEndpoint.call

                    def lose_run_reply(self: SenderEndpoint, *arguments: str) -> dict[str, object]:
                        answer = call(self, *arguments)
                        if arguments[0] == "run":
                            raise ValueError("Injected loss after real Sender acceptance")
                        return answer

                    with monkeypatch.context() as patch:
                        patch.setattr(SenderEndpoint, "call", lose_run_reply)
                        lost = _live(
                            capsys,
                            "send",
                            revision,
                            *send_options,
                            "--approve",
                            str(review["approval_id"]),
                            code=1,
                        )
                    assert lost["outcome"] == "uncertain"
                    assert lost["operation_id"] is None
                    deadline = monotonic() + 8
                    while True:
                        exit_code = main(["reconcile", revision, "--sender", str(sender)])
                        capture = capsys.readouterr()
                        reconciled = json.loads(capture.out)
                        if exit_code != 4:
                            assert exit_code == 0, (capture.out, capture.err)
                            break
                        assert monotonic() < deadline
                        sleep(0.05)
                    assert reconciled["outcome"] == "completed"
                    assert reconciled["run_id"] != result["run_id"]
                    assert reconciled["request_id"] == lost["request_id"]
                    assert grbl.program == expected * 2
                    assert len(list((root / "runs").glob("*/program.nc"))) == 2
                finally:
                    daemon.terminate()
                    daemon.wait(timeout=5)
        finally:
            grbl.stop.set()
            worker.join()
            os.close(slave)
            os.close(master)
