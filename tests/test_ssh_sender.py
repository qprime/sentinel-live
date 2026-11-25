from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

import pytest

from sentinel_live.approval import ReviewedPart, artifact_sha256
from sentinel_live.modes import PartMode
from sentinel_live.ssh_sender import SshSender


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[SshSender, ReviewedPart]:
    def run_receiver_locally(_endpoint: SshSender, command: list[str]) -> list[str]:
        return [sys.executable, *command[1:]]

    monkeypatch.setattr(SshSender, "command", run_receiver_locally)
    program = tmp_path / "source.nc"
    program.write_bytes(b"G1 X5 F100\n")
    blueprint = tmp_path / "source.svg"
    blueprint.write_bytes(b"<svg/>")
    review = ReviewedPart(
        tmp_path,
        program,
        blueprint,
        "test-plotter",
        PartMode.PLOT,
        artifact_sha256(program),
        artifact_sha256(blueprint),
        "genmitsu_4040_pro",
    )
    return SshSender("test-target", PurePosixPath(tmp_path / "staging")), review


@pytest.mark.parametrize("changed", ["program", "blueprint"])
def test_receiver_rejects_changed_approved_bytes(
    remote: tuple[SshSender, ReviewedPart], changed: str
) -> None:
    endpoint, review = remote
    data = {"program": review.program.read_bytes(), "blueprint": review.blueprint.read_bytes()}
    data[changed] = b"changed"
    with pytest.raises(ValueError, match="does not match the approved digest"):
        endpoint.stage(review, **data)
    assert endpoint.jobs_root is not None
    assert not Path(endpoint.jobs_root).exists()


def test_receiver_reuses_intact_stage_and_refuses_tampering(
    remote: tuple[SshSender, ReviewedPart],
) -> None:
    endpoint, review = remote
    program = review.program.read_bytes()
    preview = review.blueprint.read_bytes()
    staged = endpoint.stage(review, program, preview)
    assert staged == endpoint.stage(review, program, preview)
    assert Path(staged).read_bytes() == program
    blueprint = Path(staged.parent / "blueprint.svg")
    assert blueprint.read_bytes() == preview
    blueprint.chmod(0o600)
    blueprint.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Staged blueprint.svg does not match"):
        endpoint.stage(review, program, preview)
