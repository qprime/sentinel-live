from __future__ import annotations

import json
import os
import re
import select
import subprocess
import tty
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from shutil import copytree
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

import pytest
from PIL import Image, ImageColor

from sentinel_live.approval import prepare_review
from sentinel_live.cli import main
from sentinel_live.compile import CompileOutcome, CompileResult
from sentinel_live.modes import PartMode
from sentinel_live.pen_review import read_pen_review
from sentinel_live.preview import _CONTOUR
from sentinel_live.revision import load_compile, record_compile
from sentinel_live.shop import (
    Bounds,
    Machine,
    Observation,
    Point,
    SetupSource,
    ShopSetup,
    Tool,
    write_setup,
)
from sentinel_live.ssh_sender import SshSender
from sentinel_live.submit import SenderEndpoint
from sentinel_live.work_setup import WorkSetup, WorkSetupKey
from ssh_fixture import loopback_ssh

PML = """
Sheet: {width: 40mm, height: 40mm, thickness: 10mm, margin: 1mm}
children:
- Rect:
    id: rectangle
    at: {x: 10mm, y: 10mm, width: 6mm, height: 4mm}
"""
MACHINE_ID = "live-test-plotter"
COMPASS_ROSE = Path(__file__).parent / "fixtures/compass_rose.pml.yml"
Z_STEPS_PER_MM = 100.0
SETTINGS = (
    "$0=10\n$1=25\n$2=0\n$3=0\n$4=0\n$5=0\n$6=0\n$10=1\n$11=0.01\n$12=0.002\n$13=0\n$20=0\n$21=1\n$22=1\n$23=3\n"
    "$24=25.0\n$25=500.0\n$26=250\n$27=2.0\n$30=10000\n$31=0\n$32=0\n"
    f"$100=100.0\n$101=100.0\n$102={Z_STEPS_PER_MM}\n$110=1500.0\n$111=1500.0\n$112=500.0\n"
    "$120=10.0\n$121=10.0\n$122=10.0\n$130=400.0\n$131=400.0\n"
)


@dataclass(frozen=True)
class SimSetup:
    start: tuple[float, float]
    xy_max: int = 40
    z_min: int = -20
    work_zero_z: int = -5
    work_zero_xy: int = 0
    z_travel: int = 80
    quantize_z: bool = False


class FakeGrbl:
    """A serial fixture for Sender's process tests, backed only by a new pseudo-terminal."""

    def __init__(self, master: int, setup: SimSetup) -> None:
        self.master = master
        self.setup = setup
        self.stop = Event()
        self.position = {"X": setup.start[0], "Y": setup.start[1], "Z": 0.0}
        self.homes = 0
        self.work_system = 54
        self.ignore_xy_restore = False
        self.offset = {"X": setup.work_zero_xy, "Y": setup.work_zero_xy, "Z": setup.work_zero_z}
        self.manual: list[str] = []
        self.program: list[str] = []
        self.program_motion: list[tuple[str, tuple[float, ...]]] = []
        self.managed_trace: list[str] = []

    def run(self) -> None:
        line = bytearray()
        while not self.stop.is_set():
            readable, _, _ = select.select([self.master], [], [], 0.02)
            if not readable:
                continue
            for byte in os.read(self.master, 4096):
                if byte == ord("?"):
                    self.reply(
                        f"<Idle|MPos:{self.position['X']},{self.position['Y']},"
                        f"{self.position['Z']}"
                        f"|WCO:{self.offset['X']},{self.offset['Y']},{self.offset['Z']}>\n"
                    )
                elif byte == 0x18:
                    self.reply("Grbl 1.1h ['$' for help]\n")
                elif byte == ord("\n"):
                    self.execute(line.decode("ascii").rstrip("\r"))
                    line.clear()
                else:
                    line.append(byte)

    def reply(self, message: str) -> None:
        os.write(self.master, message.replace("\n", "\r\n").encode("ascii"))

    def _move(self, axis: str, target: float) -> None:
        if axis == "Z" and self.setup.quantize_z:
            target = round(target * Z_STEPS_PER_MM) / Z_STEPS_PER_MM
        self.position[axis] = target

    def execute(self, line: str) -> None:
        responses = {
            "$I": "[VER:1.1h.20190825:]\n[OPT:V,15,128]\n",
            "$$": SETTINGS + f"$132={self.setup.z_travel}.0\n",
            "$G": f"[GC:G0 G{self.work_system} G17 G21 G90 G94 M5 M9 T0 F10 S0]\n",
            "$#": "[TLO:0.000]\n",
            "$H": "",
        }
        if line == "$H":
            self.position.update(X=self.setup.start[0], Y=self.setup.start[1], Z=0.0)
            self.homes += 1
            self.manual.append(line)
        jog = re.fullmatch(r"\$J=G91G21([XYZ])(-?[\d.]+)F[\d.]+", line)
        absolute_jog = re.fullmatch(r"\$J=G21G90G53((?:[XYZ]-?[\d.]+)+)F[\d.]+", line)
        zero = re.fullmatch(r"G10L20P0(X0|Y0|Z0|X0Y0Z0)", line)
        restore = re.fullmatch(r"G21G10L20P1X(-?[\d.]+)Y(-?[\d.]+)", line)
        if restore is not None:
            if not self.ignore_xy_restore:
                self.offset.update(
                    X=self.position["X"] - float(restore[1]),
                    Y=self.position["Y"] - float(restore[2]),
                )
            self.manual.append(line)
            self.reply("ok\n")
        elif jog is not None:
            axis, distance = jog.groups()
            self._move(axis, self.position[axis] + float(distance))
            self.manual.append(line)
            self.reply("ok\n")
        elif absolute_jog is not None:
            for axis, value in re.findall(r"([XYZ])(-?[\d.]+)", absolute_jog[1]):
                self._move(axis, float(value))
            self.manual.append(line)
            self.managed_trace.append(line)
            self.reply("ok\n")
        elif zero is not None:
            for axis in zero[1][::2]:
                self.offset[axis] = self.position[axis]
            self.manual.append(line)
            self.reply("ok\n")
        elif line in responses:
            self.reply(responses[line] + "ok\n")
        elif line and not line.startswith("$"):
            self.program.append(line)
            self.managed_trace.append(line)
            if re.match(r"G[01](?=[XYZF]|$)", line):
                coordinates = dict(re.findall(r"([XYZ])(-?[\d.]+)", line))
                for axis, value in coordinates.items():
                    self._move(axis, float(value) + self.offset[axis])
                self.program_motion.append(
                    (line, tuple(self.position[axis] - self.offset[axis] for axis in "XYZ"))
                )
            self.reply("ok\n")
        elif line:
            self.reply("error:20\n")


def _program_blocks(program: bytes) -> list[str]:
    # The real Sender strips comments and spaces before transmitting.
    expected = [
        re.sub(r"\s+", "", re.sub(r"\([^()]*\)|;.*", "", line))
        for line in program.decode("ascii").splitlines()
    ]
    return [line for line in expected if line]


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


@pytest.fixture
def sender_build() -> Path:
    build = os.environ.get("SENTINEL_SENDER_BUILD")
    if build is None:
        pytest.skip("Set SENTINEL_SENDER_BUILD to run the Sender integration")
    return Path(build).resolve()


@pytest.fixture
def siblings(sender_build: Path) -> tuple[Path, str, str]:
    mill_ui = os.environ.get("SENTINEL_MILL_UI")
    mill_python = os.environ.get("SENTINEL_MILL_UI_PYTHON")
    if mill_ui is None or mill_python is None:
        pytest.skip("Set SENTINEL_MILL_UI and SENTINEL_MILL_UI_PYTHON")
    return sender_build, mill_ui, mill_python


@pytest.fixture
def pen_siblings(siblings: tuple[Path, str, str]) -> tuple[Path, str, str]:
    _, mill_ui, mill_python = siblings
    help_result = subprocess.run(
        [mill_python, "-m", "cli.mill", "--help"],
        cwd=mill_ui,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    if not re.search(r"(?m)^\s+--pen(?:\s|=|$)", help_result.stdout):
        pytest.skip("The selected Mill UI checkout does not provide the --pen interface")
    return siblings


@contextmanager
def _simulation(build: Path, setup: SimSetup) -> Iterator[tuple[SenderEndpoint, FakeGrbl, Path]]:
    service = build / "service/sentinel-service"
    with TemporaryDirectory(prefix="sentinel-live-grbl-") as directory:
        root = Path(directory)
        master, slave = os.openpty()
        tty.setraw(slave)
        grbl = FakeGrbl(master, setup)
        worker = Thread(target=grbl.run)
        worker.start()
        try:
            (root / "machine.toml").write_text(
                f"[machine]\nid='{MACHINE_ID}'\nname='Live simulated plotter'\n"
                f"controller='grbl'\nport='{os.ttyname(slave)}'\n"
                f"[envelope]\nverified=true\nx_min=0\nx_max={setup.xy_max}\n"
                f"y_min=0\ny_max={setup.xy_max}\nz_min={setup.z_min}\nz_max=0\n",
                encoding="utf-8",
            )
            config = root / "service.toml"
            config.write_text(
                "[job]\nmachine_profile='machine.toml'\njournal_root='runs'\ncheckpoint_seconds=0\n",
                encoding="utf-8",
            )
            endpoint = SenderEndpoint(build / "cli/sentinel-sender", root / "control.sock")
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
                    yield endpoint, grbl, root
                finally:
                    if daemon.poll() is None:
                        daemon.terminate()
                        daemon.wait(timeout=5)
        finally:
            grbl.stop.set()
            worker.join()
            os.close(slave)
            os.close(master)


def _target_options(endpoint: SenderEndpoint) -> list[str]:
    return [
        "--machine-id",
        MACHINE_ID,
        "--sender",
        str(endpoint.executable),
        "--socket",
        str(endpoint.socket),
    ]


@pytest.mark.parametrize("transport", ["local", "ssh"])
def test_managed_marker_approval_and_raised_return(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    transport: str,
    pen_siblings: tuple[Path, str, str],
) -> None:
    build, mill_ui, mill_python = pen_siblings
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
        "--pen",
        "whiteboard-fine",
        "--plot-clearance",
        "10",
        "--machine",
        "genmitsu_4040_pro",
    ]
    compiled = _live(capsys, *compile_args)
    revision = str(compiled["revision"])
    entry_x, entry_y = compiled["pen_review"]["entry_xy_mm"]
    assert (entry_x, entry_y) == (8, 9)
    target = ["--machine-id", MACHINE_ID]
    review = _live(capsys, "review", revision, *target)
    assert review["pen_review"] == compiled["pen_review"]
    assert review["managed"] == "marker"
    assert review["entry_work_mm"] == {"x": entry_x, "y": entry_y}
    assert review["retract_z_mm"] == 10

    ssh = loopback_ssh(tmp_path / "ssh", monkeypatch) if transport == "ssh" else nullcontext()
    with ssh as host, _simulation(build, SimSetup((0, 0))) as (endpoint, grbl, root):
        options = _target_options(endpoint)
        if host is not None:
            options.extend(["--ssh-host", host, "--remote-jobs", str(root / "staged")])
        command_options = _target_options(endpoint)
        _live(capsys, "command", "home", *command_options)
        for axis, distance in (("x", "10"), ("y", "12"), ("z", "-15")):
            _live(
                capsys,
                "command",
                "jog",
                "--axis",
                axis,
                "--distance-mm",
                distance,
                *command_options,
            )
        _live(capsys, "command", "zero", "--axis", "all", *command_options)
        original_manual = grbl.manual.copy()

        approval = ["--approve", str(review["approval_id"])]
        result = _live(capsys, "send", revision, *options, code=1)
        assert result["outcome"] == "rejected"
        assert not (Path(revision) / "submission").exists()

        unsafe_args = [*compile_args]
        unsafe_args[unsafe_args.index("--plot-clearance") + 1] = "16"
        unsafe_revision = str(_live(capsys, *unsafe_args)["revision"])
        unsafe_review = _live(capsys, "review", unsafe_revision, *target)
        unsafe_result = _live(
            capsys,
            "send",
            unsafe_revision,
            *options,
            "--approve",
            str(unsafe_review["approval_id"]),
            code=1,
        )
        assert unsafe_result["outcome"] == "failed"
        assert grbl.manual == original_manual and not grbl.program
        assert grbl.position == {"X": 10, "Y": 12, "Z": -15}

        result = _live(capsys, "send", revision, *options, *approval)
        assert result["outcome"] == "completed"
        assert result["final_work_mm"] == {"x": 0, "y": 0, "z": 10}
        expected = _program_blocks(Path(compiled["programs"][0]).read_bytes())
        assert result["completed_lines"] == result["expected_lines"] == len(expected)
        assert expected[-3:] == ["G0Z10.000", "M5", "M2"]
        assert [position for _, position in grbl.program_motion[:4]] == [
            (14, 9, 0),
            (14, 13, 0),
            (8, 13, 0),
            (8, 9, 0),
        ]
        assert grbl.managed_trace == [
            "$J=G21G90G53Z-5.000000F300.000000",
            f"$J=G21G90G53X{10 + float(entry_x):.6f}Y{12 + float(entry_y):.6f}F300.000000",
            "$J=G21G90G53Z-15.000000F60.000000",
            *expected,
            "M5",
            "$J=G21G90G53X10.000000Y12.000000F300.000000",
        ]
        assert not any(line.startswith(("M3", "M4")) for line in grbl.program)
        assert grbl.homes == 1
        assert grbl.position == {"X": 10, "Y": 12, "Z": -5}
        reconcile_options = [] if host is not None else ["--sender", str(endpoint.executable)]
        reconciled = _live(capsys, "reconcile", revision, *reconcile_options)
        assert reconciled == {**result, "step": "reconcile"}


def test_managed_marker_reports_and_retains_rounded_return(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pen_siblings: tuple[Path, str, str]
) -> None:
    build, mill_ui, mill_python = pen_siblings
    source = tmp_path / "rectangle.pml.yml"
    source.write_text(PML, encoding="utf-8")
    compiled = _live(
        capsys,
        "compile",
        str(source),
        "--mill-ui",
        mill_ui,
        "--python",
        mill_python,
        "--jobs",
        str(tmp_path / "jobs"),
        "--plot",
        "--pen",
        "whiteboard-fine",
        "--plot-clearance",
        "7.004",
        "--machine",
        "genmitsu_4040_pro",
    )
    revision = str(compiled["revision"])
    review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
    setup = SimSetup((0, 0), quantize_z=True)
    with _simulation(build, setup) as (endpoint, _grbl, _root):
        target = _target_options(endpoint)
        _live(capsys, "command", "home", *target)
        _live(capsys, "command", "jog", "--axis", "z", "--distance-mm", "-15", *target)
        _live(capsys, "command", "zero", "--axis", "all", *target)
        result = _live(
            capsys, "send", revision, *target, "--approve", review["approval_id"], code=1
        )
        assert endpoint.call("operation", str(result["operation_id"]))["outcome"] == "completed"
        assert result["outcome"] == "uncertain"
        assert result["retract_z_mm"] == 7.004
        assert result["final_work_mm"] == {"x": 0, "y": 0, "z": 7}

    reconciled = _live(capsys, "reconcile", revision, "--sender", str(endpoint.executable), code=1)
    assert reconciled == {**result, "step": "reconcile"}


def test_cabinet_panel_pen_preview_and_disconnected_motion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pen_siblings: tuple[Path, str, str]
) -> None:
    build, mill_ui, mill_python = pen_siblings
    (tmp_path / "art.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" '
        'viewBox="0 0 100 80"><path d="M0 0 L20 10 L20 20 M30 0 L50 20"/></svg>'
    )
    source = tmp_path / "cabinet-panel.pml.yml"
    source.write_text(
        """
Sheet: {width: 160mm, height: 140mm, thickness: 6mm, safe_z: 7mm}
children:
- Rect:
    id: panel
    at: {x: 80mm, y: 70mm, width: 100mm, height: 80mm}
    children:
    - Profile: {side: outside, depth: through}
    - SvgStamp: {path: art.svg, feature: engrave, depth: 0.5mm, scale: fit}
"""
    )
    profile = Path(mill_ui) / "machines/cnc/genmitsu_4040_pro.yml"
    registry = tmp_path / "machines.toml"
    registry.write_text(
        f"schema_version = 1\n[models.genmitsu_4040_pro]\n"
        f'profile_sha256 = "{sha256(profile.read_bytes()).hexdigest()}"\n'
        f'[machines.{MACHINE_ID}]\nmodel = "genmitsu_4040_pro"\n'
        f"[machines.{MACHINE_ID}.sender]\n"
        "generated_motion_bounds_verified = true\n"
        "generated_motion_bounds_mm = {x_min = 0, y_min = 0, x_max = 200, y_max = 200}\n"
    )
    with _simulation(build, SimSetup((0, 0), xy_max=200)) as (endpoint, grbl, _root):
        target = _target_options(endpoint)
        _live(capsys, "command", "home", *target)
        for axis, distance in (("x", "10"), ("y", "12"), ("z", "-15")):
            _live(capsys, "command", "jog", "--axis", axis, "--distance-mm", distance, *target)
        _live(capsys, "command", "zero", "--axis", "all", *target)
        _live(capsys, "command", "jog", "--axis", "z", "--distance-mm", "3", *target)
        setup = ["--setups", str(tmp_path / "setups")]
        _live(capsys, "setup", "save", "panel", *setup, "--bounds", "0", "0", "160", "140", *target)

        compiled = _live(
            capsys,
            "compile",
            str(source),
            "--mill-ui",
            mill_ui,
            "--python",
            mill_python,
            "--jobs",
            str(tmp_path / "jobs"),
            "--plot",
            "--pen",
            "whiteboard-fine",
            "--machine-registry",
            str(registry),
            "--machine-id",
            MACHINE_ID,
            "--work-setup",
            "panel",
            *setup,
        )
        revision = str(compiled["revision"])
        review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
        pen = review["pen_review"]
        upstream_record = json.loads(Path(pen["path"]).read_text())
        for key in ("tool_id", "tool_name", "mark_width_mm", "entry_xy_mm", "clearance_mm"):
            assert pen[key] == upstream_record[key]
        assert pen["tool_id"] == "whiteboard-fine" and pen["mark_width_mm"] == 0.5
        assert compiled["preview"]["outcome"] == "ready"
        with Image.open(compiled["preview"]["png"]) as image:
            scale = 858 / 200

            def is_marked(x: float, y: float) -> bool:
                px = int(531 + (x + 10) * scale)
                py = int(990 - (y + 12) * scale)
                return any(
                    image.getpixel((x, y)) == ImageColor.getrgb(_CONTOUR)
                    for x in range(px - 1, px + 2)
                    for y in range(py - 1, py + 2)
                )

            assert is_marked(50, 80) and is_marked(70, 60) and is_marked(110, 70)
            assert not is_marked(50, 70)  # Closing the first path would mark here.
            assert not is_marked(80, 70)  # Connecting the two strokes would mark here.

        result = _live(capsys, "send", revision, *target, "--approve", review["approval_id"])
        assert result["outcome"] == "completed"
        assert result["final_work_mm"] == {"x": 0, "y": 0, "z": 7}
        entry_x, entry_y = pen["entry_xy_mm"]
        assert (entry_x, entry_y) != (0, 0)
        assert grbl.managed_trace[:3] == [
            "$J=G21G90G53Z-8.000000F300.000000",
            f"$J=G21G90G53X{10 + entry_x:.6f}Y{12 + entry_y:.6f}F300.000000",
            "$J=G21G90G53Z-15.000000F60.000000",
        ]
        assert grbl.managed_trace[-1] == "$J=G21G90G53X10.000000Y12.000000F300.000000"
        assert not any(block.startswith(("M3", "M4")) for block in grbl.program)
        transfer = grbl.program_motion.index(("G0X90.000Y90.000", (90, 90, 7)))
        assert grbl.program_motion[transfer - 2 : transfer + 3] == [
            ("G1X70.000Y50.000F300.0", (70, 50, 0)),
            ("G0Z7.000", (70, 50, 7)),
            ("G0X90.000Y90.000", (90, 90, 7)),
            ("G1Z0.000F100.0", (90, 90, 0)),
            ("G1X130.000Y50.000F300.0", (130, 50, 0)),
        ]


@pytest.mark.parametrize("transport", ["local", "ssh"])
def test_simulated_marker_touch_off_and_lift(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    sender_build: Path,
    transport: str,
) -> None:
    ssh = loopback_ssh(tmp_path / "ssh", monkeypatch) if transport == "ssh" else nullcontext()
    setup = SimSetup((0.0, 0.0), work_zero_xy=3)
    with ssh as host, _simulation(sender_build, setup) as (endpoint, grbl, _root):
        options = _target_options(endpoint)
        if host is not None:
            options.extend(["--ssh-host", host])

        def command(*arguments: str) -> dict[str, object]:
            report = _live(capsys, "command", *arguments, *options)
            terminal = endpoint.call("operation", str(report["operation_id"]))
            for field in ("service_id", "request_id", "operation_id", "command", "outcome"):
                assert report[field] == terminal[field]
            assert terminal["outcome"] == "completed"
            assert terminal["state_after"]["controller"]["fresh"] is True
            return report

        command("home")
        before = endpoint.call("status")["state"]["position"]["offset"]
        assert (
            _live(capsys, "command", "jog", "--axis", "x", "--distance-mm", "41", *options, code=1)[
                "outcome"
            ]
            == "rejected"
        )
        assert grbl.manual == ["$H"]

        command("jog", "--axis", "x", "--distance-mm", "10")
        command("jog", "--axis", "y", "--distance-mm", "12")
        touch = command("jog", "--axis", "z", "--distance-mm", "-5.5")
        assert touch["machine_position_mm"] == {"x": 10, "y": 12, "z": -5.5}
        zero_z = command("zero", "--axis", "z")
        assert zero_z["work_position_mm"] == {"x": 7, "y": 9, "z": 0}
        after = endpoint.call("status")["state"]["position"]["offset"]
        assert (before["x_mm"], before["y_mm"]) == (after["x_mm"], after["y_mm"]) == (3, 3)
        assert after["z_mm"] == -5.5
        zero_all = command("zero", "--axis", "all")
        assert zero_all["work_position_mm"] == {"x": 0, "y": 0, "z": 0}
        lift = command("jog", "--axis", "z", "--distance-mm", "4")
        assert lift["machine_position_mm"] == {"x": 10, "y": 12, "z": -1.5}
        final = endpoint.call("operation", str(lift["operation_id"]))["state_after"]
        assert final["work_reference"] is True
        work = final["position"]["work"]
        assert (work["x_mm"], work["y_mm"], work["z_mm"]) == (0, 0, 4)
        assert grbl.manual == [
            "$H",
            "$J=G91G21X10.000000F300.000000",
            "$J=G91G21Y12.000000F300.000000",
            "$J=G91G21Z-5.500000F300.000000",
            "G10L20P0Z0",
            "G10L20P0X0Y0Z0",
            "$J=G91G21Z4.000000F300.000000",
        ]
        assert not grbl.program


@pytest.mark.parametrize("transport", ["local", "ssh"])
def test_saved_board_origin_can_be_reused_and_restored_without_motion(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    sender_build: Path,
    transport: str,
) -> None:
    profiles = tmp_path / "setups"
    session = tmp_path / "shop.json"
    machine = Machine(MACHINE_ID, Bounds(0, 0, 40, 40))
    write_setup(
        session,
        ShopSetup(
            machine=Observation(machine, SetupSource.CONFIGURATION),
            tool=Observation(Tool("marker", PartMode.PLOT), SetupSource.OPERATOR),
        ),
    )

    def setup_args(action: str) -> list[str]:
        return ["setup", action, "whiteboard", "--setups", str(profiles)]

    ssh = loopback_ssh(tmp_path / "ssh", monkeypatch) if transport == "ssh" else nullcontext()
    with ssh as host, _simulation(sender_build, SimSetup((0, 0))) as (endpoint, grbl, _root):
        options = _target_options(endpoint)
        if host is not None:
            options.extend(["--ssh-host", host])
        bounds = ["--bounds", "0", "0", "20", "15", "--no-fixtures"]
        save_args = [*setup_args("save"), *bounds, *options]
        activate_args = [*setup_args("activate"), "--shop-setup", str(session), *options]
        show_args = [*setup_args("show"), "--machine-id", MACHINE_ID]

        assert _live(capsys, *save_args, code=1)["outcome"] == "rejected"
        _live(capsys, "command", "home", *options)
        _live(capsys, "command", "jog", "--axis", "x", "--distance-mm", "10", *options)
        _live(capsys, "command", "jog", "--axis", "y", "--distance-mm", "12", *options)
        for axis in ("x", "y"):
            _live(capsys, "command", "zero", "--axis", axis, *options)
        saved = _live(capsys, *save_args)
        assert saved["observed_xy_mm"] == {"x": 10, "y": 12}
        assert _live(capsys, *show_args)["setup"] == saved["setup"]
        first = WorkSetupKey(profiles, MACHINE_ID, "whiteboard").load()
        other = WorkSetupKey(profiles, "another-machine", "whiteboard")
        other.save(WorkSetup(other.machine_id, other.name, first.origin, Bounds(0, 0, 4, 6)))
        assert other.load().stock != first.stock
        assert _live(capsys, *show_args)["setup"] == saved["setup"]

        _live(capsys, "command", "home", *options)
        before = grbl.manual.copy()
        verified = _live(capsys, *activate_args)
        assert verified["restored"] is False
        assert verified["observed_xy_mm"] == {"x": 10, "y": 12}
        assert grbl.manual == before
        result = _live(
            capsys, "check-part", str(session), "--mode", "plot", "--bounds", "1", "1", "8", "9"
        )
        assert result["outcome"] == "feasible_with_assumptions"

        outside = _live(
            capsys,
            "check-part",
            str(session),
            "--mode",
            "plot",
            "--bounds",
            "1",
            "1",
            "21",
            "9",
            code=1,
        )
        assert outside["detail"] == "Requested bounds exceed the stock"

        wrong_machine = options.copy()
        wrong_machine[1] = other.machine_id
        assert (
            _live(capsys, *setup_args("activate"), *wrong_machine, code=1)["outcome"] == "rejected"
        )
        grbl.work_system = 55
        assert _live(capsys, *activate_args, "--restore", code=1)["outcome"] == "failed"
        assert grbl.manual == before
        grbl.work_system = 54

        _live(capsys, "command", "zero", "--axis", "all", *options)
        before = grbl.manual.copy()
        mismatch = _live(capsys, *activate_args, code=1)
        assert mismatch["observed_xy_mm"] == {"x": 0, "y": 0}
        assert mismatch["expected_xy_mm"] == {"x": 10, "y": 12}
        assert grbl.manual == before

        grbl.ignore_xy_restore = True
        failed = _live(capsys, *activate_args, "--restore", code=1)
        assert failed["observed_xy_mm"] == {"x": 0, "y": 0}
        assert failed["outcome"] == "failed"
        grbl.ignore_xy_restore = False
        before_position = grbl.position.copy()
        before_z = grbl.offset["Z"]
        restored = _live(capsys, *activate_args, "--restore")
        assert restored["restored"] is True
        assert restored["observed_xy_mm"] == {"x": 10, "y": 12}
        assert grbl.position == before_position
        assert grbl.offset["Z"] == before_z
        assert grbl.manual[len(before) :] == ["G21G10L20P1X-10.000000Y-12.000000"] * 2
        assert endpoint.call("status")["state"]["work_reference"] is False

        _live(capsys, "command", "zero", "--axis", "z", *options)
        assert endpoint.call("status")["state"]["work_reference"] is True

        alternate = WorkSetupKey(profiles, MACHINE_ID, "other-board")
        alternate.save(WorkSetup(MACHINE_ID, alternate.name, Point(11, 13), first.stock))
        grbl.offset.update(X=11, Y=13)
        adopted = _live(
            capsys, "setup", "activate", alternate.name, "--setups", str(profiles), *options
        )
        assert adopted["restored"] is False
        assert endpoint.call("status")["state"]["work_reference"] is False
        assert grbl.offset["Z"] == before_z


def _record_pen_submission(revision: Path) -> Path:
    output = revision / "output"
    copytree(Path(__file__).parent / "fixtures/pen_submission", output)
    program = output / "submission.plot.nc"
    blueprint = program.with_suffix(".svg")
    machine_profile = "genmitsu_4040_pro"
    pen_review = read_pen_review(
        program, blueprint, machine_profile=machine_profile, tool_id="whiteboard-medium"
    )
    record_compile(
        CompileResult(
            outcome=CompileOutcome.READY,
            output_dir=output,
            programs=(program,),
            blueprints=(blueprint,),
            mode=PartMode.PLOT,
            machine_profile=machine_profile,
            pen_review=pen_review,
        )
    )
    return program


@pytest.mark.parametrize("transport", ["local", "ssh"])
def test_real_sender_submits_once_and_recovers_lost_reply(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    transport: str,
    sender_build: Path,
) -> None:
    sender = sender_build / "cli/sentinel-sender"
    first = tmp_path / "first"
    program = _record_pen_submission(first).read_bytes()
    expected = _program_blocks(program)

    ssh = loopback_ssh(tmp_path / "ssh", monkeypatch) if transport == "ssh" else nullcontext()
    with (
        ssh as host,
        _simulation(sender_build, SimSetup((4, 5), xy_max=150)) as (endpoint, grbl, root),
    ):
        settings = endpoint.call("settings")
        assert settings["outcome"] == "completed", settings
        assert settings["details"]["settings"]["130"] == "400.0"
        assert endpoint.call("home")["outcome"] == "completed"
        _live(
            capsys,
            "command",
            "jog",
            "--axis",
            "z",
            "--distance-mm",
            "-5",
            *_target_options(endpoint),
        )
        _live(capsys, "command", "zero", "--axis", "all", *_target_options(endpoint))
        setup = ["--setups", str(tmp_path / "setups")]
        _live(
            capsys,
            "setup",
            "save",
            "board",
            "--bounds",
            "0",
            "0",
            "115",
            "75",
            *setup,
            *_target_options(endpoint),
        )
        assert not grbl.program
        send_options = _target_options(endpoint)
        reconcile_options = ["--sender", str(sender)]
        remote_jobs = root / "remote jobs'folder"
        if host is not None:
            send_options.extend(["--ssh-host", host, "--remote-jobs", str(remote_jobs)])
            reconcile_options = []
        revision = str(first)
        review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
        assert _live(capsys, "send", revision, *send_options, code=1)["outcome"] == "rejected"
        assert not grbl.program
        assert not remote_jobs.exists()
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
        assert grbl.program == [*expected, "M5"]
        assert (root / "runs" / str(result["run_id"]) / "program.nc").read_bytes() == program
        if host is not None:
            staged = remote_jobs / str(review["approval_id"])
            assert (staged / "program.nc").read_bytes() == program
            assert (staged / "blueprint.svg").read_bytes() == Path(
                str(review["blueprint"])
            ).read_bytes()
            assert staged.stat().st_mode & 0o777 == 0o700
            assert (staged / "program.nc").stat().st_mode & 0o777 == 0o400

        # Sender retires its verified reference when the job completes.
        local = _target_options(endpoint)
        _live(capsys, "setup", "activate", "board", *setup, *local)
        _live(capsys, "command", "jog", "--axis", "z", "--distance-mm", "-3", *local)
        _live(capsys, "command", "zero", "--axis", "z", *local)
        second = tmp_path / "second"
        _record_pen_submission(second)
        revision = str(second)
        review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
        call = SenderEndpoint.call

        def lose_run_reply(self: SenderEndpoint, *arguments: str) -> dict[str, object]:
            answer = call(self, *arguments)
            if arguments[0] == "run":
                assert answer["outcome"] == "accepted", answer
                raise ValueError("Injected loss after real Sender acceptance")
            return answer

        with monkeypatch.context() as patch:
            if host is None:
                patch.setattr(SenderEndpoint, "call", lose_run_reply)
            else:
                patch.setenv("SENTINEL_TEST_LOSE_RUN_REPLY", "1")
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
            exit_code = main(["reconcile", revision, *reconcile_options])
            capture = capsys.readouterr()
            reconciled = json.loads(capture.out)
            if exit_code == 0:
                break
            assert reconciled["outcome"] in ("pending", "uncertain"), (capture.out, capture.err)
            assert monotonic() < deadline, (capture.out, capture.err)
            sleep(0.05)
        assert reconciled["outcome"] == "completed"
        assert reconciled["run_id"] != result["run_id"]
        assert reconciled["request_id"] == lost["request_id"]
        assert grbl.program == [*expected, "M5"] * 2
        assert len(list((root / "runs").glob("*/program.nc"))) == 2
        if host is not None:
            third = tmp_path / "third"
            _record_pen_submission(third)
            revision = str(third)
            reviewed = prepare_review(load_compile(Path(revision)), MACHINE_ID)
            endpoint = SshSender(host, PurePosixPath(remote_jobs))
            staged = endpoint.stage(reviewed, program, reviewed.blueprint.read_bytes())
            tampered = Path(staged.parent / "blueprint.svg")
            tampered.chmod(0o600)
            tampered.write_text("<svg/>", encoding="utf-8")
            rejected = _live(
                capsys,
                "send",
                revision,
                *send_options,
                "--approve",
                reviewed.approval_id,
                code=1,
            )
            assert rejected["outcome"] == "rejected"
            assert not (Path(revision) / "submission").exists()
            assert grbl.program == [*expected, "M5"] * 2
            assert len(list((root / "runs").glob("*/program.nc"))) == 2


@pytest.mark.parametrize("transport", ["local", "ssh"])
def test_simulated_home_then_approved_compass_rose(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    siblings: tuple[Path, str, str],
    transport: str,
) -> None:
    build, mill_ui, mill_python = siblings
    # Leave clearance for the engraved program's park at G54 X0 Y0 Z100.
    setup = SimSetup(
        (0.0, 0.0), xy_max=350, z_min=-150, work_zero_z=-110, work_zero_xy=5, z_travel=150
    )
    ssh = loopback_ssh(tmp_path / "ssh", monkeypatch) if transport == "ssh" else nullcontext()
    with ssh as host, _simulation(build, setup) as (endpoint, grbl, root):
        options = _target_options(endpoint)
        if host is not None:
            options.extend(["--ssh-host", host])
        assert endpoint.call("status")["state"]["machine_reference"] is False
        home = _live(capsys, "command", "home", *options)
        assert home["outcome"] == "completed" and home["controller_state"] == "Idle"
        assert grbl.homes == 1
        assert not grbl.program
        terminal_home = endpoint.call("operation", str(home["operation_id"]))
        assert terminal_home["state_after"]["machine_reference"] is True
        machine = terminal_home["state_after"]["position"]["machine"]
        assert (machine["x_mm"], machine["y_mm"], machine["z_mm"]) == (0, 0, 0)

        compiled = _live(
            capsys,
            "compile",
            str(COMPASS_ROSE),
            "--mill-ui",
            mill_ui,
            "--python",
            mill_python,
            "--jobs",
            str(tmp_path / "jobs"),
            "--machine",
            "altmill_4x4",
        )
        assert compiled["mode"] == "mill"
        programs = compiled["programs"]
        assert isinstance(programs, list) and len(programs) == 1
        program = Path(programs[0]).read_bytes()
        expected = _program_blocks(program)
        assert any(line.startswith("M3") for line in expected)
        revision = str(compiled["revision"])
        review = _live(capsys, "review", revision, "--machine-id", MACHINE_ID)
        send_options = (
            options
            if host is None
            else [
                *options,
                "--remote-jobs",
                str(root / "staged"),
            ]
        )
        assert _live(capsys, "send", revision, *send_options, code=1)["outcome"] == "rejected"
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
        assert result["expected_lines"] == result["completed_lines"] == len(expected)
        assert result["controller_state"] == "Idle" and result["alarm"] is None
        assert grbl.homes == 1 and grbl.program == expected
        assert (root / "runs" / str(result["run_id"]) / "program.nc").read_bytes() == program
        print(
            json.dumps(
                {
                    "transport": transport,
                    "machine_id": MACHINE_ID,
                    "home_operation": home["operation_id"],
                    "home_outcome": home["outcome"],
                    "compass_rose_run": result["run_id"],
                    "outcome": result["outcome"],
                    "expected_lines": result["expected_lines"],
                    "completed_lines": result["completed_lines"],
                    "controller_state": "Idle",
                    "alarm": result["alarm"],
                },
                separators=(",", ":"),
            )
        )
