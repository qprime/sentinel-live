# Design and specify a change

1. Read the request, the relevant [design](../design.md) and [invariants](../invariants/README.md), and any existing implementation and tests. For an integration change, check the current sibling interface where the handoff occurs.
2. Describe the operator's goal or the failure being fixed. Record a reproduction or supporting evidence when available.
3. Name the owning component, the affected interfaces, and the decisions the change must preserve. For machine commands, identify any change to the shared command list, state requirements, and expected results. For part jobs, identify the inputs, outputs, and the approval boundary.
4. Write observable acceptance criteria. Include any failure case that could appear successful, such as a compiler error with output files or a rejected command followed by an `Idle` report. Identify which checks use fixtures, simulation, or supervised hardware observation.
5. Record durable decisions in the owning design or invariant document and link them from the issue. Once scope and success criteria are clear, follow [Implement a change](implement.md).
