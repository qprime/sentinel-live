# Review and close out a change

## Review

1. Read the request or issue, the diff, and the affected [design](../design.md), [invariants](../invariants/README.md), and [Python convention](../../conventions/python.md). For a spec, check that the ownership and acceptance criteria are clear.
2. Trace the normal and failure paths through the changed interfaces. Check that the command list is authoritative, approval precedes a part send, compiler failure prevents sending, and the final result reflects available evidence. Apply the checks relevant to the diff.
3. Report actionable findings with a location, evidence, and consequence. Recheck fixes and run the [applicable verification](implement.md#verify-a-change).

## Closeout

Summarize what changed, which checks ran, and any outstanding integration or hardware checks. When closing a tracked issue, link the implementation and verification evidence once its acceptance criteria are met. Stage only changes that belong to the task when committing.
