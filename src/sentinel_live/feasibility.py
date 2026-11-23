from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from sentinel_live.modes import PartMode
from sentinel_live.shop import Bounds, Observation, ShopSetup


class FeasibilityOutcome(StrEnum):
    READY = "ready"
    WITH_ASSUMPTIONS = "feasible_with_assumptions"
    NEEDS_CLARIFICATION = "needs_clarification"
    INFEASIBLE = "infeasible"


@dataclass(frozen=True)
class PartRequest:
    bounds: Bounds
    mode: PartMode
    tool_id: str | None = None


@dataclass(frozen=True)
class Feasibility:
    outcome: FeasibilityOutcome
    detail: str


def _unavailable(fact: Observation[object] | None, label: str) -> str:
    if fact is None:
        return f"Confirm {label}"
    if fact.stale:
        return f"Reconfirm {label}"
    return ""


def check_part(request: PartRequest, setup: ShopSetup) -> Feasibility:
    machine, stock, tool, origin, fixtures = (
        setup.machine,
        setup.stock,
        setup.tool,
        setup.work_zero,
        setup.fixtures,
    )
    for fact, label in (
        (machine, "machine and XY envelope"),
        (stock, "stock bounds"),
        (tool, "loaded tool"),
        (origin, "work zero"),
        (fixtures, "fixture locations"),
    ):
        detail = _unavailable(fact, label)
        if detail:
            return Feasibility(FeasibilityOutcome.NEEDS_CLARIFICATION, detail)

    assert machine is not None and stock is not None and tool is not None
    assert origin is not None and fixtures is not None
    if tool.value.mode != request.mode:
        return Feasibility(FeasibilityOutcome.INFEASIBLE, "Loaded tool does not support this mode")
    if request.tool_id is not None and tool.value.tool_id != request.tool_id:
        return Feasibility(FeasibilityOutcome.INFEASIBLE, "Requested tool is not loaded")
    if not stock.value.contains(request.bounds):
        return Feasibility(FeasibilityOutcome.INFEASIBLE, "Requested bounds exceed the stock")
    if not machine.value.bounds.contains(request.bounds.translate(origin.value)):
        return Feasibility(FeasibilityOutcome.INFEASIBLE, "Requested bounds exceed machine travel")
    if any(fixture.intersects(request.bounds) for fixture in fixtures.value):
        return Feasibility(FeasibilityOutcome.INFEASIBLE, "Requested bounds intersect a fixture")
    if request.tool_id is None:
        return Feasibility(
            FeasibilityOutcome.WITH_ASSUMPTIONS, f"Use the loaded tool {tool.value.tool_id}"
        )
    return Feasibility(FeasibilityOutcome.READY, "Requested XY bounds fit the recorded setup")
