# First plot integration contract

This is the proposed first-delivery contract for [issue #4](https://github.com/qprime/sentinel-live/issues/4). The evidence below describes the current sibling tools. The proposed Pi handoff, job workspace, and approval binding are ready for owner review before the send path is implemented.

## Compile and artifact handoff

Live takes an explicit mill_ui checkout, compiler interpreter, and jobs directory. Invoke `python -m cli.mill --input <pml> --out <output>` from the checkout using that interpreter. Keep PML at its authored path so relative assets remain available. Create a private `output/` directory under a new revision because mill_ui's default CLI behavior cleans its output directory. Keep the compiler's stderr for diagnostics.

| Compiler result | Live result |
| --- | --- |
| Exit `0` with a current SVG and non-empty `.nc` outputs | Ready for review. Retain the SVG and all program paths for this compile. |
| Exit `3` | Design rejected. Retain artifacts for diagnosis and produce no sendable result. |
| Exit `1` or `2`, failed invocation, or exit `0` with missing or empty required artifacts | Compile error. Explain the missing artifact or process failure. |

Each new compile gets a new revision, including retries from the same PML. A first plot has one continuous contour, one program, and a matching SVG. Pass `--plot` and the optional `--plot-stroke-width` to mill_ui, then require a matching `.plot.nc` and `.plot.svg` pair. Use the [fixed-Z guarantees](../design.md#fixed-z-plotting) and return an error if the requested mode is unavailable. [mill_ui #254](https://github.com/qprime/mill_ui/issues/254)

### Machine selection

Live requires a machine profile for fixed-Z output and forwards its name to mill_ui for travel validation. Use `--machine-registry /path/to/machines.toml --machine-id <id>` for an installed machine. Use `--machine <profile>` to supply a mill_ui model name directly for offline planning.

The local TOML registry declares integer `schema_version = 1`. An entry under `[machines.<id>]` selects a `model` whose key in `[models.<profile>]` matches the mill_ui YAML basename. The model's `profile_sha256` pins those YAML bytes. Live checks the profile in the configured `MILL_UI_MACHINES_DIR` or the mill_ui checkout's `machines` directory before issuing the compile. The compile result contains `machine_profile`, with `machine_id` and `machine_profile_sha256` for a registry compile.

Confirm the physical target at review and verify the preview's G54 start on the installed machine before sending. Commissioned bounds and the current work origin remain separate from the model's planning envelope.

## Approval and submission

1. Show the operator the SVG for the exact compile revision together with the target machine and the mode. Ask for explicit approval of that revision. Declining, recompiling, changing the mode or target, or changing the SVG or program invalidates the approval.
2. Bind the approval to the revision ID, physical target, compiled machine profile and its registry digest when available, mode, and SHA-256 digests of the preview and single `.nc` file. A registry compile can only be approved for its recorded machine ID. Reject a multi-file job at the first send entry point. Check the approved files again before submission and stage the approved bytes in a job-specific private location.
3. Use the real `sentinel-sender` CLI directly in local simulation. For the hardware milestone, the proposed split is to compile and review on the workstation, transfer the approved program to a job-specific path on the Pi, and invoke the Pi CLI over SSH under the Sender service account. Verify the program digest on the Pi before `run`. Sender stages and hashes the file it opens. Check the installed service, account, and available staging location when setting up the bench.
4. Use `sentinel-sender status --json` for readiness and service identity. Require a ready connection and a fresh `Idle` observation for part submission. Sender independently checks readiness before sending. Use one recorded request ID for one operator-authorized submission and bind it to the observed service ID. Invoke `sentinel-sender run FILE --json` and retain the service, operation, and run IDs when available.
5. Preserve uncertainty if the CLI times out or loses the connection after submission can have happened. Reconcile with `operation ID` when known, or with Sender status, events, and the run journal. Any further motion requires a new operator decision.

The [Sender command contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/commands.md) documents the Pi path, service identity, and waiting CLI behavior. The [journal contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/journal.md) documents the staged program hash and counts.

## Result verification

For a part submission, require a valid terminal JSON result from the bound Sender instance and submitted operation, a matching job run ID under `state_after.job`, `outcome` and job state of `completed`, and a fresh `Idle` controller observation with a null alarm. Require `state_after.job.total_lines` to be positive and the `transmitted`, `accepted`, and `completed` counters under `state_after.job.progress` to match it. An accepted result stays pending. Explicit rejection or failure is preserved, and incomplete or mismatched terminal evidence stays uncertain.

Use Sender's `total_lines` as the expected count for the approved and staged program. Sender parses the exact staged file, strips comments and blank lines, and counts only sendable blocks. A raw file line count or mill_ui's report cannot substitute for that denominator. Live verifies the run identity and compares the reported counts. Capture `source_line` for diagnostics when present.

For an explicit machine command, use the command list's expected state and the command-specific evidence from its own result. A prior command rejection remains a rejection even if a later status read shows `Idle`.

The proposed Live result is one machine-readable JSON line with `step` and `outcome`. Verification of part jobs also carries the available operation and run IDs, expected and completed counts, controller state, and alarm. Write process diagnostics to stderr. Sender's `physical_motion` field remains `unverified`. The supervised test supplies the physical plot evidence.

The [Sender snapshot](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/service/machine_service.cpp#L400-L455), [progress fields](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/service/command_protocol.cpp#L154-L159), and [program parser](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/core/program.cpp#L227-L253) are the sources for these fields.

Example Live verification lines for a one-block simulated program, derived from those fields. An interrupted wait can leave counts or controller evidence unknown.

```jsonl
{"step":"verify","outcome":"completed","operation_id":"example-run","run_id":"example-run","expected_lines":1,"completed_lines":1,"controller_state":"Idle","alarm":null}
{"step":"verify","outcome":"uncertain","operation_id":"example-run","run_id":"example-run","expected_lines":null,"completed_lines":null,"controller_state":null,"alarm":null}
```

## Simulation and acceptance

Use the Sender process-test topology for local integration: the real CLI and service, an isolated Unix socket, and a fake GRBL controller on a pseudo-terminal. Sender's existing rig is scoped to its own tests. Live's reusable end-to-end harness still needs a way to supply a PML-generated program to the equivalent setup. The standalone grblsim CLI exposes TCP, while this Sender uses a serial transport. Record the bridge or fixture chosen before the first Live end-to-end run.

| Ticket | First checks |
| --- | --- |
| [#2 Compile](https://github.com/qprime/sentinel-live/issues/2) | Successful compile returns the artifacts from that invocation. Exit `3` with a diagnostic SVG stays rejected. An invocation failure or exit `0` with missing artifacts cannot become ready. A subsequent compile cannot reuse files from a previous revision. |
| [#6 Verify](https://github.com/qprime/sentinel-live/issues/6) | A comment plus one sendable command expects one line. Accepted, delayed `Idle`, mismatched count, stale state, alarms, and malformed or interrupted replies never become verified completions. A rejected command remains rejected. |
| [#7 Approve and send](https://github.com/qprime/sentinel-live/issues/7) | Decline, stale approval, changed bytes, wrong target, or an unsafe preflight produces zero `run` calls. One valid approval produces one call. A lost reply preserves uncertainty and generates zero automatic resubmissions. |
| [#8 First plot](https://github.com/qprime/sentinel-live/issues/8) | After mill_ui #254, compile and review the rectangle at its intended scale and verify the zero-Z, spindle-off program in simulation. Verify the visible rectangle and fixed tip height on the Genmitsu under explicit operator authorization. |

## Evidence and review

- Sender `d0e837c`. Eight existing focused tests passed on macOS using the simulated controller. They cover fresh Idle after the final acknowledgement, durable completion, controller errors, CLI output, restart and deduplication, and a bounded jog. The process cases need permission to bind a local Unix socket. See the [process tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/service_process_test.cpp) and [job integration tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/job_controller_test.cpp).
- mill_ui `979a76f`. Five focused CLI tests passed through the repository test wrapper. Also ran the real CLI with the shipped machine configuration and PML inputs from the [CLI tests](https://github.com/qprime/mill_ui/blob/979a76f4f1cb341253ae5791076d0e036e53f209/tests/test_cli_integration.py). The valid profile exited `0` and wrote `profile-9.53mm.nc` and `part.pml.svg`. An out-of-bounds profile and a missing roundover tool each exited `3` and wrote the SVG, metrics, and machining summary with zero `.nc` outputs. All three runs had empty stdout. These captures establish the existing compile boundary. The fixed-Z compile is tracked in mill_ui #254.

Owner review for #4 should confirm where Live runs for the first hardware trial, how the operator submits approval tied to a revision, and the local simulation fixture. The Python scaffold in [#5](https://github.com/qprime/sentinel-live/issues/5) can proceed independently.
