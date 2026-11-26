# Sentinel Live invariants

These rules describe the intended runtime. See the [design](../design.md) for ownership and current implementation status. When a rule changes, update its owning design and verification together.

| Rule | Where to verify it |
| --- | --- |
| Language interpretation is the only probabilistic stage. Feasibility checks, compilation, sending, and verification run deterministically. | [Pipeline](../design.md#the-pipeline-front-to-back) |
| mill_ui owns PML compilation and G-code generation. SentinelSender owns controller communication and execution. Live invokes their public interfaces. | [mill_ui boundary](../design.md#how-live-sits-against-mill_ui) · [Sender boundary](../design.md#how-live-sits-against-sentinelsender) |
| Interpretation and dispatch use the same loaded command list. Dispatch requires supported arguments and fresh allowed-from state on the selected machine. Jog also requires a verified machine reference, finite machine position, and a verified jog envelope. | [Command ownership](../design.md#ownership) |
| Jog keeps its Sender connection through the result. Sender owns movement limits and coordinate readback. A single-axis zero preserves the other offsets. | [Command ownership](../design.md#ownership) |
| A direct command completes only with the matching Sender operation, fresh `Idle` on the selected machine, no alarm, and the required position evidence. Pending, rejected, failed, and uncertain outcomes stay distinct from completion. | [Command verification](../design.md#ownership) |
| A named work setup binds usable bounds to one machine and a measured G54 XY origin. Activation requires fresh Sender evidence. Restoring a mismatch requires explicit intent and preserves the physical position and Z offset. | [Named work setups](../design.md#named-work-setups) |
| A part job requires a successful compile and explicit operator approval of its blueprint before Live submits it to Sender. Revising the part requires approval of the newly compiled blueprint. | [Approval boundary](../design.md#the-pipeline-front-to-back) |
| A material preview ties the compiled work geometry to the selected machine and recorded setup in a common XY frame. Missing or stale preview evidence yields an unavailable result with no PNG. | [Material layout preview](../design.md#material-layout-preview) |
| An SSH submission stages the approved SVG and program on the Sender host and verifies both digests there before dispatch. | [Approval and submission](../contracts/first-plot.md#approval-and-submission) |
| One approved revision yields at most one Sender submission attempt. Live records request identity before dispatch and reconciles uncertain results through read operations. | [Submission and reconciliation](../contracts/first-plot.md#approval-and-submission) |
| A pen plot marks the compiled strokes at work Z zero with the spindle off and lifts to the compiled clearance between strokes and at the end. The material preview preserves scale, open ends, and gaps. | [Pen plotting](../design.md#pen-plotting) |
| Pen approval binds the target and exact NC, SVG, and validated review record. Live derives the managed marker entry and retract from the record. Completion requires matching Sender evidence and a confirmed return to work XY zero at or above that retract height. | [First plot contract](../contracts/first-plot.md#approval-and-submission) |
| Verification reports the observed result. A Live entry point emits one stable, machine-readable result line on stdout and logs diagnostics on stderr. | [Verification](../design.md#what-7-compares) · [Python convention](../../conventions/python.md#sentinel-live-deltas) |
