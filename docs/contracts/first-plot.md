# First plot integration contract

This contract describes the first-delivery interfaces for [issue #4](https://github.com/qprime/sentinel-live/issues/4). [Issue #7](https://github.com/qprime/sentinel-live/issues/7) implements review and submission with Live and Sender on the same host. The workstation-to-Pi deployment remains a proposal for the hardware trial.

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

1. `compile` records the output in its private revision directory and returns the revision path. `review REVISION --machine-id ID` returns the SVG, program, mode, target, and an approval ID binding the revision and both artifact digests. Show the operator the SVG and the target and mode for that revision.
2. On an affirmative operator decision, pass that ID to `send REVISION --machine-id ID --approve APPROVAL_ID --socket PATH`. Send rechecks the compile record and both files. Changed artifacts, an approval ID from a different revision, an absent approval, a failed compile, or multiple programs prevent submission. A registry compile binds the physical machine ID and the planning profile digest.
3. Live runs on the Sender host under the account that can access the selected local Unix socket. It checks the Sender machine ID and requires a ready connection with fresh `Idle` and no alarm. Sender separately checks admission and the program against its installed machine and coordinate evidence. The read-only settings command reports firmware configuration and can help check bench setup.
4. Live copies the verified program bytes into a private, per-revision submission directory and persists the request ID, program digest, service ID, socket and event cursor before invoking `sentinel-sender run FILE --submit --json`. The request is bound to the observed service ID. Sender stages and hashes the file it opens. Each revision records at most one submission attempt, including across concurrent calls.
5. Live retains the initial receipt and checks `operation ID` for the terminal result. A lost reply or wait timeout leaves the result uncertain. `reconcile REVISION` uses the stored receipt or searches Sender's events by request ID, then queries the operation. When the service restarts or its events are no longer available, use the retained submission record and Sender journal to investigate. Reconciliation issues only read operations.
6. The proposed split for the hardware trial compiles and reviews on the workstation and transfers the reviewed job to the Pi under the Sender account. Verify the staged digest on the Pi before dispatch if that topology is selected. [Issue #4](https://github.com/qprime/sentinel-live/issues/4) tracks the hardware setup decision.

The [Sender command contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/commands.md) documents the Pi path, service identity, and waiting CLI behavior. The [journal contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/journal.md) documents the staged program hash and counts.

## Result verification

For a part submission, require a valid terminal JSON result from the bound Sender instance and submitted operation, a matching job run ID under `state_after.job`, `outcome` and job state of `completed`, and a fresh `Idle` controller observation with a null alarm. Require `state_after.job.total_lines` to be positive and the `transmitted`, `accepted`, and `completed` counters under `state_after.job.progress` to match it. An accepted result stays pending. Explicit rejection or failure is preserved, and incomplete or mismatched terminal evidence stays uncertain.

Use Sender's `total_lines` as the expected count for the approved and staged program. Sender parses the exact staged file, strips comments and blank lines, and counts only sendable blocks. A raw file line count or mill_ui's report cannot substitute for that denominator. Live verifies the run identity and compares the reported counts. Capture `source_line` for diagnostics when present.

For an explicit machine command, use the command list's expected state and the command-specific evidence from its own result. A prior command rejection remains a rejection even if a later status read shows `Idle`.

Live emits one machine-readable JSON line with `step` and `outcome`. Submission and reconciliation also identify the revision and carry the available service, request, operation and run IDs, expected and completed counts, controller state, and alarm. Write process diagnostics to stderr. Sender's `physical_motion` field remains `unverified`. The supervised test supplies the physical plot evidence.

The [Sender snapshot](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/service/machine_service.cpp#L400-L455), [progress fields](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/service/command_protocol.cpp#L154-L159), and [program parser](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/core/program.cpp#L227-L253) are the sources for these fields.

Example Live verification lines for a one-block simulated program, derived from those fields. An interrupted wait can leave counts or controller evidence unknown.

```jsonl
{"step":"verify","outcome":"completed","operation_id":"example-run","run_id":"example-run","expected_lines":1,"completed_lines":1,"controller_state":"Idle","alarm":null}
{"step":"verify","outcome":"uncertain","operation_id":"example-run","run_id":"example-run","expected_lines":null,"completed_lines":null,"controller_state":null,"alarm":null}
```

## Simulation and acceptance

The Live process test uses the real mill_ui, Sender CLI and Sender service
with a fresh Unix socket and a fake GRBL controller on a pseudo-terminal.
It exercises read-only settings, one approved rectangle, a decline, and
reconciliation after a lost submission reply. To run it with locally built
Sender binaries and an installed mill_ui checkout:

```sh
export SENTINEL_SENDER_BUILD="$HOME/Code/SentinelSender/build/dev"
export SENTINEL_MILL_UI="$HOME/Code/mill_ui"
export SENTINEL_MILL_UI_PYTHON="$SENTINEL_MILL_UI/.venv/bin/python"
python -m pytest tests/test_sender_integration.py
```

| Ticket | First checks |
| --- | --- |
| [#2 Compile](https://github.com/qprime/sentinel-live/issues/2) | Successful compile returns the artifacts from that invocation. Exit `3` with a diagnostic SVG stays rejected. An invocation failure or exit `0` with missing artifacts cannot become ready. A subsequent compile cannot reuse files from a previous revision. |
| [#6 Verify](https://github.com/qprime/sentinel-live/issues/6) | A comment plus one sendable command expects one line. Accepted, delayed `Idle`, mismatched count, stale state, alarms, and malformed or interrupted replies never become verified completions. A rejected command remains rejected. |
| [#7 Approve and send](https://github.com/qprime/sentinel-live/issues/7) | Decline, stale approval, changed bytes, wrong target, or an unsafe preflight produces zero `run` calls. One valid approval produces one call. A lost reply preserves uncertainty and generates zero automatic resubmissions. |
| [#8 First plot](https://github.com/qprime/sentinel-live/issues/8) | After mill_ui #254, compile and review the rectangle at its intended scale and verify the zero-Z, spindle-off program in simulation. Verify the visible rectangle and fixed tip height on the Genmitsu under explicit operator authorization. |

## Evidence and review

- Sender `d0e837c`. Eight existing focused tests passed on macOS using the simulated controller. They cover fresh Idle after the final acknowledgement, durable completion, controller errors, CLI output, restart and deduplication, and a bounded jog. The process cases need permission to bind a local Unix socket. See the [process tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/service_process_test.cpp) and [job integration tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/job_controller_test.cpp).
- mill_ui `979a76f`. Five focused CLI tests passed through the repository test wrapper. Also ran the real CLI with the shipped machine configuration and PML inputs from the [CLI tests](https://github.com/qprime/mill_ui/blob/979a76f4f1cb341253ae5791076d0e036e53f209/tests/test_cli_integration.py). The valid profile exited `0` and wrote `profile-9.53mm.nc` and `part.pml.svg`. An out-of-bounds profile and a missing roundover tool each exited `3` and wrote the SVG, metrics, and machining summary with zero `.nc` outputs. All three runs had empty stdout. These captures establish the existing compile boundary. The fixed-Z compile is tracked in mill_ui #254.

The first hardware trial still needs the operating topology and the supervised rectangle evidence from [#8](https://github.com/qprime/sentinel-live/issues/8).
