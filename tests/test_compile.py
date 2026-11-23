from __future__ import annotations

import json
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from sentinel_live.approval import approval_matches, confirm_review, prepare_review
from sentinel_live.cli import main
from sentinel_live.compile import CompileConfig, CompileOutcome, PlotOptions, compile_pml
from sentinel_live.machine_registry import MachineSelection
from sentinel_live.modes import PartMode

COMPILER = """
import argparse
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--machine")
parser.add_argument("--plot", action="store_true")
parser.add_argument("--plot-stroke-width", type=float)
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
if args.plot and case in ("plot-compiler", "genmitsu-plot"):
    (args.out / "part.plot.nc").write_text("G1 X2")
    (args.out / "part.plot.svg").write_text(
        f"<svg stroke-width='{args.plot_stroke_width}' id='{args.plot_svg_stroke}'/>"
    )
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
    ready = compile_pml(source, config, plot=PlotOptions(0.5, "chosen-outline"))
    assert ready.outcome is CompileOutcome.READY
    assert ready.mode is PartMode.PLOT
    assert ready.machine_profile == "genmitsu_4040_pro"
    assert ready.blueprints[0].read_text() == "<svg stroke-width='0.5' id='chosen-outline'/>"
    source.write_text("valid")
    wrong_mode = compile_pml(source, config, plot=PlotOptions())
    assert wrong_mode.outcome is CompileOutcome.ERROR
    assert not wrong_mode.programs and not wrong_mode.blueprints


def test_plot_requires_an_explicit_profile_before_compiling(
    workspace: tuple[Path, CompileConfig],
) -> None:
    source, config = workspace
    source.write_text("plot-compiler")
    result = compile_pml(source, config, plot=PlotOptions())
    assert result.outcome is CompileOutcome.ERROR
    assert "requires --machine" in result.diagnostic
    assert not config.jobs_root.exists()
    with pytest.raises(ValueError, match="nonempty"):
        replace(config, machine_profile=" ")


def test_plot_approval_binds_the_compiled_profile(workspace: tuple[Path, CompileConfig]) -> None:
    source, config = workspace
    config = replace(config, machine_profile="genmitsu_4040_pro")
    source.write_text("plot-compiler")
    result = compile_pml(source, config, plot=PlotOptions())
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
    compiled = compile_pml(source, config, plot=PlotOptions())
    approval = confirm_review(prepare_review(compiled, "lab-genmitsu"), approved=True)
    assert approval_matches(approval, compiled, "lab-genmitsu")
    assert not approval_matches(approval, compiled, "another-genmitsu")
    assert not approval_matches(
        approval, replace(compiled, machine_profile_sha256="changed"), "lab-genmitsu"
    )

    profile.write_bytes(b"name: changed machine\n")
    rejected = compile_pml(source, config, plot=PlotOptions())
    assert rejected.outcome is CompileOutcome.ERROR
    assert "differs from the registry" in rejected.diagnostic
    assert rejected.output_dir is None
