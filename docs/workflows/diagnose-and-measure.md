# Diagnose and measure

## Diagnose a pipeline problem

1. Record the input, expected result, actual result, and relevant tool revisions. Reduce it to the smallest reproducible case.
2. Find the first stage where the evidence diverges. For interpretation, inspect the generated PML or selected command. For compilation, inspect the exit status, stderr and artifacts. For sending, inspect the command, sender result, controller state and alarms.
3. Reproduce the failing handoff with the same input using the owning tool's documented interface. Use simulation for controller tests. To compare timing, repeat the same workload with the same inputs and configuration and record the revisions and elapsed times.
4. Fix the cause in the [component that owns it](../design.md#ownership). Re-run the reproduction and any relevant [verification checks](implement.md#verify-a-change).

## Diagnose an agent-workflow problem

Start with the behavior you observed and follow the route from [AGENTS.md](../../AGENTS.md) to the document the agent used. Identify the missing or conflicting instruction and adjust its owning document. Use the root instructions for repository-wide rules and the linked workflow for task-specific steps.
