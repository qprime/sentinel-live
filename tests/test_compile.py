from __future__ import annotations

import json
import sys
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from PIL import Image, ImageColor

from sentinel_live.approval import approval_matches, confirm_review, prepare_review
from sentinel_live.cli import main
from sentinel_live.compile import CompileConfig, CompileOutcome, PlotOptions, compile_pml
from sentinel_live.machine_registry import (
    MachineSelection,
    load_planning_profile,
    load_preview_travel,
)
from sentinel_live.modes import PartMode
from sentinel_live.preview import _CONTOUR, _GRID, _ORIGIN, _TRAVEL, _TRAVEL_EDGE
from sentinel_live.preview_publication import PreviewStore, preview_server
from sentinel_live.shop import (
    Bounds,
    Machine,
    Observation,
    Point,
    SetupSource,
    ShopSetup,
    write_setup,
)
from sentinel_live.work_setup import WorkSetup, WorkSetupKey

COMPILER = """
import argparse
import json
import re
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--machine")
parser.add_argument("--plot", action="store_true")
parser.add_argument("--pen")
parser.add_argument("--plot-clearance", type=float)
parser.add_argument("--plot-svg-stroke")
args = parser.parse_args()
case = args.input.read_text()
args.out.mkdir()
print("compiler diagnostic", file=sys.stderr)
if case == "reject":
    (args.out / "unsafe.nc").write_text("diagnostic program")
    (args.out / "review.svg").write_text("<svg/>")
    sys.exit(3)
if case == "crash":
    sys.exit(1)
if case == "genmitsu-plot" and (not args.plot or args.machine != "genmitsu_4040_pro"):
    sys.exit(1)
if args.plot and (
    case in ("plot-compiler", "genmitsu-plot", "no-plot-json")
    or case.startswith(("layout:", "pen-record:"))
):
    (args.out / "part.plot.nc").write_text("G1 X2")
    svg = (
        case.removeprefix("layout:") if case.startswith("layout:")
        else (
            f'<svg xmlns="http://www.w3.org/2000/svg" id="{args.plot_svg_stroke}">'
            '<g transform="translate(0,20) scale(1,-1)" stroke-width="1">'
            '<polyline points="1,2 2,2"/></g></svg>'
        )
    )
    (args.out / "part.plot.svg").write_text(svg)
    match = re.search(r'points="([-\\d.]+),([-\\d.]+)', svg)
    record = dict(
        schema_version=1, machine_profile=args.machine, program="part.plot.nc",
        preview="part.plot.svg", tool_id=args.pen, tool_name="Test Pen", mark_width_mm=1,
        entry_xy_mm=[float(match[1]), float(match[2])] if match else [1, 2],
        clearance_mm=5 if args.plot_clearance is None else args.plot_clearance,
        start_z_mm=0, work_coordinate_system="G54", spindle="off",
    )
    if case.startswith("pen-record:"):
        record.update(json.loads(case.removeprefix("pen-record:")))
    if case != "no-plot-json":
        (args.out / "part.plot.json").write_text(json.dumps(record))
    sys.exit(0)
if case != "no-program":
    (args.out / "program.nc").write_text("" if case == "empty" else "G1 X2")
if case == "two-programs":
    (args.out / "second.nc").write_text("G1 X1")
if case != "no-svg":
    (args.out / "review.svg").write_text("<svg/>")
"""


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, CompileConfig]:
    compiler = tmp_path / "compiler checkout"
    (compiler / "cli").mkdir(parents=True)
    (compiler / "cli" / "__init__.py").touch()
    (compiler / "cli" / "mill.py").write_text(COMPILER, encoding="utf-8")
    return tmp_path / "example part.pml.yml", CompileConfig(
        compiler, Path(sys.executable), tmp_path / "jobs"
    )


def test_compile_retains_current_artifacts(workspace: tuple[Path, CompileConfig]) -> None:
    source, config = workspace
    source.write_text("two-programs")
    result = compile_pml(source, config)
    assert result.outcome is CompileOutcome.READY
    assert [file.name for file in result.programs] == ["program.nc", "second.nc"]
    assert [file.name for file in result.blueprints] == ["review.svg"]
    assert result.stderr == "compiler diagnostic\n"


@pytest.mark.parametrize(
    ("case", "outcome", "returncode"),
    [
        ("reject", CompileOutcome.DESIGN_REJECTED, 3),
        ("crash", CompileOutcome.ERROR, 1),
        ("no-svg", CompileOutcome.ERROR, 0),
        ("no-program", CompileOutcome.ERROR, 0),
        ("empty", CompileOutcome.ERROR, 0),
    ],
)
def test_unsuccessful_recompile_cannot_reuse_artifacts(
    workspace: tuple[Path, CompileConfig], case: str, outcome: CompileOutcome, returncode: int
) -> None:
    source, config = workspace
    source.write_text("valid")
    first = compile_pml(source, config)
    source.write_text(case)
    result = compile_pml(source, config)
    assert result.output_dir != first.output_dir
    assert first.programs[0].is_file()
    assert result.outcome is outcome
    assert result.returncode == returncode
    assert result.programs == result.blueprints == ()


def test_missing_interpreter_reports_invocation_error(
    workspace: tuple[Path, CompileConfig],
) -> None:
    source, config = workspace
    source.write_text("valid")
    result = compile_pml(source, replace(config, python=config.jobs_root / "missing-python"))
    assert result.outcome is CompileOutcome.ERROR
    assert result.returncode is None
    assert "missing-python" in result.diagnostic


def test_approval_matches_exact_review_revision_and_artifacts(
    workspace: tuple[Path, CompileConfig],
) -> None:
    source, config = workspace
    source.write_text("valid")
    result = compile_pml(source, config)
    review = prepare_review(result, "test-machine")
    assert confirm_review(review, approved=False) is None
    approval = confirm_review(review, approved=True)
    assert approval_matches(approval, result, "test-machine")
    assert not approval_matches(approval, result, "other-machine")
    assert not approval_matches(approval, replace(result, mode=PartMode.PLOT), "test-machine")
    assert not approval_matches(approval, compile_pml(source, config), "test-machine")
    result.blueprints[0].write_text("<svg id='changed'/>")
    assert not approval_matches(approval, result, "test-machine")
    result.blueprints[0].write_text("<svg/>")
    result.programs[0].write_text("G1 X3")
    assert not approval_matches(approval, result, "test-machine")


def test_plot_uses_explicit_compiler_mode_and_matching_outputs(
    workspace: tuple[Path, CompileConfig],
) -> None:
    source, config = workspace
    config = replace(config, machine_profile="genmitsu_4040_pro")
    source.write_text("plot-compiler")
    ready = compile_pml(source, config, plot=PlotOptions("test-pen", 3.5, "chosen-outline"))
    assert ready.outcome is CompileOutcome.READY
    assert ready.mode is PartMode.PLOT
    assert ready.machine_profile == "genmitsu_4040_pro"
    assert 'id="chosen-outline"' in ready.blueprints[0].read_text()
    assert ready.pen_review is not None
    assert ready.pen_review.tool_id == "test-pen"
    assert ready.pen_review.mark_width_mm == 1
    assert ready.pen_review.clearance_mm == 3.5
    source.write_text("valid")
    wrong_mode = compile_pml(source, config, plot=PlotOptions("test-pen"))
    assert wrong_mode.outcome is CompileOutcome.ERROR
    assert not wrong_mode.programs and not wrong_mode.blueprints


@pytest.mark.parametrize(
    ("override", "diagnostic"),
    [
        (None, "Missing Mill UI .plot.json"),
        ({"schema_version": 2}, "Unsupported pen review schema"),
        ({"schema_version": True}, "Unsupported pen review schema"),
        ({"tool_id": "other-pen"}, "tool_id does not match"),
        ({"machine_profile": "other-machine"}, "machine_profile does not match"),
        ({"program": "other.plot.nc"}, "program does not match"),
        ({"preview": "other.plot.svg"}, "preview does not match"),
        ({"entry_xy_mm": [True, 2]}, "finite entry X"),
        ({"entry_xy_mm": [1, 3]}, "Pen SVG start does not match"),
        ({"mark_width_mm": 0}, "positive mark width"),
        ({"mark_width_mm": 0.5}, "Pen SVG stroke width does not match"),
        ({"clearance_mm": float("inf")}, "finite clearance"),
        ({"start_z_mm": 1}, "start at work Z zero"),
        ({"work_coordinate_system": "G55"}, "requires G54"),
        ({"spindle": "on"}, "requires G54 and spindle off"),
    ],
)
def test_plot_requires_a_valid_matching_pen_record(
    workspace: tuple[Path, CompileConfig], override: dict[str, object] | None, diagnostic: str
) -> None:
    source, config = workspace
    config = replace(config, machine_profile="genmitsu_4040_pro")
    source.write_text("no-plot-json" if override is None else "pen-record:" + json.dumps(override))
    result = compile_pml(source, config, plot=PlotOptions("test-pen"))
    assert result.outcome is CompileOutcome.ERROR
    assert result.returncode == 0
    assert diagnostic in result.diagnostic
    assert result.programs == result.blueprints == ()
    assert result.pen_review is None


def test_plot_requires_an_explicit_profile_before_compiling(
    workspace: tuple[Path, CompileConfig],
) -> None:
    source, config = workspace
    source.write_text("plot-compiler")
    result = compile_pml(source, config, plot=PlotOptions("test-pen"))
    assert result.outcome is CompileOutcome.ERROR
    assert "requires --machine" in result.diagnostic
    assert not config.jobs_root.exists()
    with pytest.raises(ValueError, match="nonempty"):
        replace(config, machine_profile=" ")


def test_plot_reports_an_svg_encoding_error(workspace: tuple[Path, CompileConfig]) -> None:
    source, config = workspace
    config = replace(config, machine_profile="genmitsu_4040_pro")
    source.write_text('layout:<?xml version="1.0" encoding="unknown-svg-encoding"?><svg/>')
    result = compile_pml(source, config, plot=PlotOptions("test-pen"))
    assert result.outcome is CompileOutcome.ERROR
    assert "Invalid plot SVG" in result.diagnostic


def test_plot_approval_binds_the_compiled_profile(workspace: tuple[Path, CompileConfig]) -> None:
    source, config = workspace
    config = replace(config, machine_profile="genmitsu_4040_pro")
    source.write_text("plot-compiler")
    result = compile_pml(source, config, plot=PlotOptions("test-pen"))
    review = prepare_review(result, "shop-genmitsu")
    approval = confirm_review(review, approved=True)
    assert review.machine_profile == "genmitsu_4040_pro"
    assert approval_matches(approval, result, "shop-genmitsu")
    other_profile = replace(result, machine_profile="altmill_4x4")
    assert not approval_matches(approval, other_profile, "shop-genmitsu")
    assert not approval_matches(approval, replace(result, machine_profile=None), "shop-genmitsu")


def test_compile_cli_emits_one_result_line(
    workspace: tuple[Path, CompileConfig], capsys: pytest.CaptureFixture[str]
) -> None:
    source, config = workspace
    source.write_text("valid")
    assert (
        main(
            [
                "compile",
                str(source),
                "--mill-ui",
                str(config.mill_ui_root),
                "--python",
                str(config.python),
                "--jobs",
                str(config.jobs_root),
            ]
        )
        == 0
    )
    output = capsys.readouterr()
    assert len(output.out.splitlines()) == 1
    assert json.loads(output.out)["outcome"] == "ready"


def test_compile_cli_passes_explicit_plot_machine(
    workspace: tuple[Path, CompileConfig], capsys: pytest.CaptureFixture[str]
) -> None:
    source, config = workspace
    source.write_text("genmitsu-plot")
    assert (
        main(
            [
                "compile",
                str(source),
                "--mill-ui",
                str(config.mill_ui_root),
                "--python",
                str(config.python),
                "--jobs",
                str(config.jobs_root),
                "--plot",
                "--pen",
                "test-pen",
                "--machine",
                "genmitsu_4040_pro",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "ready"
    assert result["mode"] == "plot"
    assert result["machine_profile"] == "genmitsu_4040_pro"


def test_registry_plot_checks_profile_and_binds_review_to_physical_machine(
    workspace: tuple[Path, CompileConfig],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, config = workspace
    source.write_text("genmitsu-plot")
    monkeypatch.setenv("MILL_UI_MACHINES_DIR", "shop-models")
    models = config.mill_ui_root / "shop-models" / "cnc"
    models.mkdir(parents=True)
    profile = models / "genmitsu_4040_pro.yml"
    profile_bytes = b"name: test machine\n"
    profile.write_bytes(profile_bytes)
    digest = sha256(profile_bytes).hexdigest()
    registry = source.parent / "machines.toml"
    registry.write_text(
        f'schema_version = 1\n[models.genmitsu_4040_pro]\nprofile_sha256 = "{digest}"\n'
        '[machines.lab-genmitsu]\nmodel = "genmitsu_4040_pro"\n'
    )
    args = [
        "compile",
        str(source),
        "--mill-ui",
        str(config.mill_ui_root),
        "--python",
        str(config.python),
        "--jobs",
        str(config.jobs_root),
        "--plot",
        "--pen",
        "test-pen",
        "--machine-registry",
        str(registry),
        "--machine-id",
    ]

    assert main([*args, "unknown"]) == 1
    assert json.loads(capsys.readouterr().out)["outcome"] == "error"
    assert not config.jobs_root.exists()
    assert main([*args, "lab-genmitsu"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "ready"
    assert result["machine_id"] == "lab-genmitsu"
    assert result["machine_profile_sha256"] == digest
    config = replace(config, machine_selection=MachineSelection(registry, "lab-genmitsu"))
    compiled = compile_pml(source, config, plot=PlotOptions("test-pen"))
    approval = confirm_review(prepare_review(compiled, "lab-genmitsu"), approved=True)
    assert approval_matches(approval, compiled, "lab-genmitsu")
    assert not approval_matches(approval, compiled, "another-genmitsu")
    assert not approval_matches(
        approval, replace(compiled, machine_profile_sha256="changed"), "lab-genmitsu"
    )

    profile.write_bytes(b"name: changed machine\n")
    rejected = compile_pml(source, config, plot=PlotOptions("test-pen"))
    assert rejected.outcome is CompileOutcome.ERROR
    assert "differs from the registry" in rejected.diagnostic
    assert rejected.output_dir is None


_PREVIEW_MACHINE = "lab-genmitsu"
_PREVIEW_TRAVEL = Bounds(0, 0, 500, 286)
_PREVIEW_STOCK = Bounds(-25, -20, 190, 170)
_PREVIEW_ORIGIN = Point(75, 50)


def _plot_svg(shape: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -6 280 306">'
        '<g transform="translate(0,300.0) scale(1,-1)" stroke-width="1" fill="none">'
        f'{shape}</g><text y="-4">Start G54</text></svg>'
    )


@pytest.fixture
def preview_args(workspace: tuple[Path, CompileConfig]) -> list[str]:
    source, config = workspace
    profiles = config.mill_ui_root / "machines" / "cnc"
    profiles.mkdir(parents=True)
    profile = profiles / "genmitsu_4040_pro.yml"
    profile.write_text("name: test machine\n")
    registry = source.parent / "machines.toml"
    registry.write_text(
        f"schema_version = 1\n[models.genmitsu_4040_pro]\n"
        f'profile_sha256 = "{sha256(profile.read_bytes()).hexdigest()}"\n'
        "[models.genmitsu_4040_pro.mill_ui.envelope]\n"
        "x_min = 0\ny_min = 0\nx_max = 510\ny_max = 290\n"
        f'\n[machines.{_PREVIEW_MACHINE}]\nmodel = "genmitsu_4040_pro"\n'
        f"\n[machines.{_PREVIEW_MACHINE}.sender]\n"
        "generated_motion_bounds_verified = true\n"
        "generated_motion_bounds_mm = { x_min = 0, y_min = 0, x_max = 500, y_max = 286 }\n"
    )
    return [
        "compile",
        str(source),
        "--mill-ui",
        str(config.mill_ui_root),
        "--python",
        str(config.python),
        "--jobs",
        str(config.jobs_root),
        "--plot",
        "--pen",
        "test-pen",
        "--machine-registry",
        str(registry),
        "--machine-id",
        _PREVIEW_MACHINE,
    ]


def test_compile_previews_the_named_setup_and_revised_plot(
    preview_args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = WorkSetupKey(tmp_path, _PREVIEW_MACHINE, "whiteboard")
    key.save(WorkSetup(_PREVIEW_MACHINE, key.name, _PREVIEW_ORIGIN, _PREVIEW_STOCK))
    args = [*preview_args, "--work-setup", key.name, "--setups", str(tmp_path)]
    source = Path(args[1])
    source.write_text("layout:" + _plot_svg('<polyline points="30,40 50,40 50,65"/>'))

    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["preview"]["outcome"] == "ready"
    first_png = Path(first["preview"]["png"])
    assert first_png == Path(first["revision"]) / "preview.png"
    with Image.open(first_png) as image:
        assert image.format == "PNG"
        assert image.size == (1920, 1080)
        # The 286 mm travel fits in 858 pixels. With the offset G54 origin,
        # work (0, 0) lands at (435, 840), with +Y up at 3 pixels per mm.
        assert image.getpixel((210, 132)) == ImageColor.getrgb(_TRAVEL_EDGE)
        assert image.getpixel((435, 840)) == ImageColor.getrgb(_ORIGIN)
        assert image.getpixel((435, 798)) == ImageColor.getrgb(_ORIGIN)
        assert image.getpixel((475, 840)) == ImageColor.getrgb(_ORIGIN)
        assert image.getpixel((585, 375)) == ImageColor.getrgb(_GRID)
        assert image.getpixel((585, 250)) == ImageColor.getrgb(_TRAVEL)
        assert image.getpixel((555, 720)) == ImageColor.getrgb(_CONTOUR)

    source.write_text("layout:" + _plot_svg('<polyline points="70,80 90,80 90,105"/>'))
    assert main(args) == 0
    revised = json.loads(capsys.readouterr().out)
    revised_png = Path(revised["preview"]["png"])
    assert revised["revision"] != first["revision"]
    assert revised_png == Path(revised["revision"]) / "preview.png"
    with Image.open(revised_png) as image:
        assert image.getpixel((555, 720)) != ImageColor.getrgb(_CONTOUR)
        assert image.getpixel((675, 600)) == ImageColor.getrgb(_CONTOUR)
    assert first_png.is_file()

    source.write_text("reject")
    assert main(args) == 3
    failed = json.loads(capsys.readouterr().out)
    assert failed["preview"]["outcome"] == "unavailable"
    assert failed["preview"]["png"] is None
    assert not (Path(failed["revision"]) / "preview.png").exists()


def test_live_view_reads_published_compiles_over_http(
    preview_args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = WorkSetupKey(tmp_path, _PREVIEW_MACHINE, "whiteboard")
    key.save(WorkSetup(_PREVIEW_MACHINE, key.name, _PREVIEW_ORIGIN, _PREVIEW_STOCK))
    state = tmp_path / "preview.sqlite3"
    args = [*preview_args, "--work-setup", key.name, "--setups", str(tmp_path)]
    publish_args = [*args, "--publish-preview", "--preview-state", str(state)]
    source = Path(args[1])
    with preview_server(("127.0.0.1", 0), PreviewStore(state)) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)

        def get_preview(etag: str | None = None) -> tuple[int, dict[str, str], bytes]:
            headers = {"Accept": "image/png", "Cache-Control": "no-cache"}
            if etag is not None:
                headers["If-None-Match"] = etag
            connection.request("GET", "/preview.png", headers=headers)
            with connection.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()

        try:
            status, _, png = get_preview()
            assert (status, png) == (204, b"")
            source.write_text("layout:" + _plot_svg('<polyline points="30,40 50,40"/>'))
            assert main(publish_args) == 0
            first = json.loads(capsys.readouterr().out)
            assert first["publication"] == {"outcome": "published", "diagnostic": None}
            status, headers, png = get_preview()
            assert status == 200
            assert headers["Content-Type"] == "image/png"
            assert headers["Cache-Control"] == "no-cache"
            assert png == Path(first["preview"]["png"]).read_bytes()
            etag = headers["ETag"]
            status, headers, png = get_preview(etag)
            assert (status, headers["ETag"], png) == (304, etag, b"")

            source.write_text("layout:" + _plot_svg('<polyline points="70,80 90,80"/>'))
            assert main(args) == 0
            assert "publication" not in json.loads(capsys.readouterr().out)
            assert get_preview(etag)[0] == 304
            assert main(publish_args) == 0
            revised = json.loads(capsys.readouterr().out)
            status, headers, png = get_preview(etag)
            assert status == 200
            assert headers["ETag"] != etag
            assert png == Path(revised["preview"]["png"]).read_bytes()

            source.write_text("reject")
            assert main(publish_args) == 3
            assert json.loads(capsys.readouterr().out)["publication"]["outcome"] == "cleared"
            status, _, png = get_preview(headers["ETag"])
            assert (status, png) == (204, b"")

            source.write_text("layout:" + _plot_svg('<polyline points="70,80 90,80"/>'))
            assert main(publish_args) == 0
            capsys.readouterr()
            assert get_preview()[0] == 200
            assert main(["preview", "clear", "--preview-state", str(state)]) == 0
            assert json.loads(capsys.readouterr().out) == {
                "step": "preview-clear",
                "outcome": "cleared",
            }
            status, _, png = get_preview(headers["ETag"])
            assert (status, png) == (204, b"")
        finally:
            connection.close()
            server.shutdown()
            thread.join()


def test_compile_previews_open_and_disconnected_strokes_using_the_shop_snapshot(
    preview_args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = Path(preview_args[1])
    source.write_text(
        "layout:"
        + _plot_svg('<polyline points="30,40 50,40 50,55"/><polyline points="60,55 70,55"/>')
    )
    snapshot = tmp_path / "shop.json"
    setup = ShopSetup(
        machine=Observation(Machine(_PREVIEW_MACHINE, _PREVIEW_TRAVEL), SetupSource.CONFIGURATION),
        stock=Observation(_PREVIEW_STOCK, SetupSource.OPERATOR),
        work_zero=Observation(_PREVIEW_ORIGIN, SetupSource.CONTROLLER),
    )
    write_setup(snapshot, setup)
    args = [*preview_args, "--shop-setup", str(snapshot)]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    with Image.open(result["preview"]["png"]) as image:
        assert image.getpixel((555, 720)) == ImageColor.getrgb(_CONTOUR)
        assert image.getpixel((585, 690)) == ImageColor.getrgb(_CONTOUR)
        assert image.getpixel((555, 698)) != ImageColor.getrgb(_CONTOUR)
        assert image.getpixel((600, 675)) != ImageColor.getrgb(_CONTOUR)
        assert image.getpixel((630, 675)) == ImageColor.getrgb(_CONTOUR)

    write_setup(snapshot, replace(setup, stock=None))
    assert main(args) == 0
    missing = json.loads(capsys.readouterr().out)
    assert missing["preview"] == {
        "outcome": "unavailable",
        "png": None,
        "diagnostic": "Record usable material bounds for the preview",
    }

    write_setup(
        snapshot,
        replace(setup, work_zero=Observation(_PREVIEW_ORIGIN, SetupSource.CONTROLLER, stale=True)),
    )
    assert main(args) == 0
    stale = json.loads(capsys.readouterr().out)
    assert stale["preview"]["outcome"] == "unavailable"
    assert "Reconfirm the work origin" in stale["preview"]["diagnostic"]

    write_setup(
        snapshot,
        replace(
            setup,
            machine=Observation(
                Machine("wrong-machine", _PREVIEW_TRAVEL), SetupSource.CONFIGURATION
            ),
        ),
    )
    assert main(args) == 0
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["preview"]["outcome"] == "unavailable"
    assert "compiled machine" in mismatch["preview"]["diagnostic"]

    write_setup(snapshot, setup)
    source.write_text("layout:<svg/>")
    assert main(args) == 1
    malformed = json.loads(capsys.readouterr().out)
    assert malformed["outcome"] == "error"
    assert malformed["preview"]["outcome"] == "unavailable"
    assert "group of work-coordinate strokes" in malformed["preview"]["diagnostic"]
    assert not (Path(malformed["revision"]) / "preview.png").exists()


def test_preview_travel_falls_back_to_the_configured_profile(preview_args: list[str]) -> None:
    registry = Path(preview_args[preview_args.index("--machine-registry") + 1])
    registry.write_text(registry.read_text().replace("verified = true", "verified = false"))
    selection = MachineSelection(registry, _PREVIEW_MACHINE)
    travel = load_preview_travel(selection, load_planning_profile(selection))
    assert travel.bounds == Bounds(0, 0, 510, 290)
    assert travel.from_profile
