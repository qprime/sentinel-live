from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from sentinel_live.feasibility import FeasibilityOutcome, PartRequest, check_part
from sentinel_live.modes import PartMode
from sentinel_live.shop import (
    Bounds,
    Machine,
    Observation,
    Point,
    SetupSource,
    ShopSetup,
    Tool,
    read_setup,
    write_setup,
)

SETUP = ShopSetup(
    machine=Observation(Machine("sim", Bounds(-100, -100, 0, 0)), SetupSource.CONFIGURATION),
    stock=Observation(Bounds(0, 0, 50, 50), SetupSource.OPERATOR),
    tool=Observation(Tool("fine-tip", PartMode.PLOT), SetupSource.OPERATOR),
    work_zero=Observation(Point(-60, -60), SetupSource.CONTROLLER),
    fixtures=Observation((), SetupSource.OPERATOR),
)
PART = PartRequest(Bounds(2, 2, 40, 40), PartMode.PLOT, "fine-tip")


def test_shop_snapshot_round_trips_and_can_be_replaced(tmp_path: Path) -> None:
    path = tmp_path / "setup.json"
    write_setup(path, SETUP)
    first = read_setup(path)
    assert first == SETUP
    replacement = replace(
        first,
        tool=Observation(Tool("wide-tip", PartMode.PLOT), SetupSource.OPERATOR),
        stock=Observation(Bounds(0, 0, 45, 45), SetupSource.OPERATOR),
    )
    write_setup(path, replacement)
    assert read_setup(path) == replacement
    assert first == SETUP


def test_ready_and_assumed_tool() -> None:
    assert check_part(PART, SETUP).outcome is FeasibilityOutcome.READY
    result = check_part(replace(PART, tool_id=None), SETUP)
    assert result.outcome is FeasibilityOutcome.WITH_ASSUMPTIONS
    assert "fine-tip" in result.detail


def test_missing_or_stale_fact_requires_clarification() -> None:
    assert check_part(PART, replace(SETUP, fixtures=None)).detail == "Confirm fixture locations"
    result = check_part(
        PART, replace(SETUP, work_zero=Observation(Point(-60, -60), SetupSource.CONTROLLER, True))
    )
    assert result.outcome is FeasibilityOutcome.NEEDS_CLARIFICATION
    assert result.detail == "Reconfirm work zero"


def test_rejects_fixture_overlap_wrong_tool_and_machine_overtravel() -> None:
    clamp = Observation((Bounds(30, 30, 40, 45),), SetupSource.OPERATOR)
    assert check_part(PART, replace(SETUP, fixtures=clamp)).outcome is FeasibilityOutcome.INFEASIBLE
    assert (
        check_part(replace(PART, mode=PartMode.MILL), SETUP).outcome
        is FeasibilityOutcome.INFEASIBLE
    )
    near_limit = Observation(Point(-10, -10), SetupSource.CONTROLLER)
    result = check_part(PART, replace(SETUP, work_zero=near_limit))
    assert result.outcome is FeasibilityOutcome.INFEASIBLE
    assert "machine travel" in result.detail
