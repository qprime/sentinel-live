# First plot integration contract

This contract describes the first-delivery interfaces for [issue #4](https://github.com/qprime/sentinel-live/issues/4). Live runs on Skytech or another Linux workstation. The Genmitsu's Sender CLI and service stay on `cncpi`. [Issue #7](https://github.com/qprime/sentinel-live/issues/7) provides the same-host submission path used by simulation.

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

### Marker setup

Home as needed, establish G54 X/Y zero at the board origin, and touch off
the marker to set G54 Z zero. Lift the marker after touch-off. Read the
contour entry from the preview's `Start G54` label. Confirm a retract height
that clears the board and fixtures on both XY travel legs and fits the
verified machine envelope. Issue #8 targets 10 mm of work Z clearance.

## Approval and submission

1. `compile` records the output in its private revision directory and returns the revision path. `review REVISION --machine-id ID` returns the SVG, program, mode, target, and an approval ID binding the revision and both artifact digests. Show the operator the SVG and the target and mode for that revision.
   For the managed marker run, add `--managed marker --entry-x X --entry-y Y --retract-z Z`.
   Show the G54 contour entry and retract height alongside the preview.
   The approval ID binds those values and the managed run mode.
2. On an affirmative operator decision, pass that ID to `send REVISION --machine-id ID --approve APPROVAL_ID --socket PATH`. Send rechecks the compile record and both files. Changed artifacts, an approval ID from a different revision, an absent approval, a failed compile, or multiple programs prevent submission. A registry compile binds the physical machine ID and the planning profile digest.
   Repeat the managed marker arguments exactly as reviewed at `send`.
3. For the Genmitsu, Live reaches the Pi through `--ssh-host cncpi` and uses
   the service account `squinlan` with `/run/sentinel-sender/control.sock`.
   Configure noninteractive OpenSSH and trust the Pi's host key before use.
   Live requires strict host key checking. It calls the installed binary
   at `/opt/sentinel-sender/current/bin/sentinel-sender` with the explicit
   socket. Use co-located Sender for local simulation by omitting the SSH
   option.
4. Live confirms the target ID and a ready connection with fresh `Idle` and
   no alarm. On the Pi, a Python standard-library receiver checks the
   approval ID and both digests, then stages the approved bytes in an
   account-owned directory. The default is
   `~/.local/state/sentinel-live/staged/<approval_id>/` on the Pi.
   `--remote-jobs` selects a different absolute private root. The Pi only
   needs Python 3.11 or later for staging and its existing Sender installation.
5. Live checks readiness and service identity again after transfer. It saves
   the request ID, program digest, host, socket, staged path, service ID,
   and event cursor on Skytech before invoking
   `sentinel-sender run FILE --submit --json` on the Pi. Sender checks
   its own admission, coordinates, and bounds. It journals the staged file
   it uses. A managed marker submission records the approved plan and adds
   its arguments to the single `run` call. A Sender rejection ends the
   attempt. Each revision records at most one submission attempt.
6. Live retains the initial receipt and checks `operation ID` for the terminal
   result. A lost SSH reply or wait timeout leaves the outcome uncertain.
   `reconcile REVISION` reconnects to the recorded Sender host and uses the
   receipt or event history to identify the original request. After a service
   restart or event expiry, use the saved request and Sender journal to
   investigate. Reconciliation issues only read operations.

The [Sender command contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/commands.md) documents the Pi path, service identity, and waiting CLI behavior. The [journal contract](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/docs/contracts/journal.md) documents the staged program hash and counts.

## Result verification

For a part submission, require a valid terminal JSON result from the bound Sender instance and submitted operation, a matching job run ID under `state_after.job`, `outcome` and job state of `completed`, and a fresh `Idle` controller observation with a null alarm. Require `state_after.job.total_lines` to be positive and the `transmitted`, `accepted`, and `completed` counters under `state_after.job.progress` to match it. An accepted result stays pending. Explicit rejection or failure is preserved, and incomplete or mismatched terminal evidence stays uncertain.

Use Sender's `total_lines` as the expected count for the approved and staged program. Sender parses the exact staged file, strips comments and blank lines, and counts only sendable blocks. A raw file line count or mill_ui's report cannot substitute for that denominator. Live verifies the run identity and compares the reported counts. Capture `source_line` for diagnostics when present.

For a managed marker run, require terminal `details` identifying marker
mode, the approved `entry_work` X/Y, and the approved `retract_z_mm`.
Require confirmed `final_work` within Sender's 0.04 mm XY tolerance at work
zero and at or above the approved retract Z. Live reports `final_work_mm`
when it verifies the raised return. `reconcile` uses the saved plan.
To check a saved reply directly, give `verify --run-id` the approved
managed marker arguments.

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
reconciliation after a lost submission reply. The SSH case adds temporary
OpenSSH keys and a loopback SSH server, checks both files on the Sender
host, and drops the SSH reply after an accepted submission. The compass rose
case runs Live homing and one explicitly approved engraving against the same
simulated controller, both locally and over OpenSSH. The managed marker test
covers changed and declined approval, clearance rejection before motion,
the entry and return trace, and reconciliation through both transports.
Use locally built Sender binaries and an installed mill_ui checkout. The
engraving case uses mill_ui's native CAM build.

```sh
export SENTINEL_SENDER_BUILD="$HOME/Code/SentinelSender/build/dev"
export SENTINEL_MILL_UI="$HOME/Code/mill_ui"
export SENTINEL_MILL_UI_PYTHON="$SENTINEL_MILL_UI/.venv/bin/python"
export SENTINEL_TEST_SSHD=/usr/sbin/sshd
python -m pytest -rP tests/test_sender_integration.py
```

| Ticket | First checks |
| --- | --- |
| [#2 Compile](https://github.com/qprime/sentinel-live/issues/2) | Successful compile returns the artifacts from that invocation. Exit `3` with a diagnostic SVG stays rejected. An invocation failure or exit `0` with missing artifacts cannot become ready. A subsequent compile cannot reuse files from a previous revision. |
| [#6 Verify](https://github.com/qprime/sentinel-live/issues/6) | A comment plus one sendable command expects one line. Accepted, delayed `Idle`, mismatched count, stale state, alarms, and malformed or interrupted replies never become verified completions. A rejected command remains rejected. |
| [#7 Approve and send](https://github.com/qprime/sentinel-live/issues/7) | Decline, stale approval, changed bytes, wrong target, or an unsafe preflight produces zero `run` calls. One valid approval produces one call. A lost reply preserves uncertainty and generates zero automatic resubmissions. |
| [#8 First plot](https://github.com/qprime/sentinel-live/issues/8) | Simulate the approved rectangle at design scale, with raised travel to the contour, drawing at work Z zero, and raised return to work XY zero. Before the supervised Genmitsu run, record the installed revisions, work zero, verified bounds, and clearance for both traverses. With explicit operator authorization, verify the visible rectangle and record Sender's terminal result. |
| [#9 Direct command and part](https://github.com/qprime/sentinel-live/issues/9) | Reject unknown commands and missing, stale, or disallowed state before dispatch. Verify simulated homing, then a reviewed and approved compass rose, with Sender's terminal evidence for both. |

## Evidence and review

- Sender `d0e837c`. Eight existing focused tests passed on macOS using the simulated controller. They cover fresh Idle after the final acknowledgement, durable completion, controller errors, CLI output, restart and deduplication, and a bounded jog. The process cases need permission to bind a local Unix socket. See the [process tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/service_process_test.cpp) and [job integration tests](https://github.com/qprime/SentinelSender/blob/d0e837caea96f3861cde58ac841d7d1608f81639/tests/job_controller_test.cpp).
- mill_ui `979a76f`. Five focused CLI tests passed through the repository test wrapper. Also ran the real CLI with the shipped machine configuration and PML inputs from the [CLI tests](https://github.com/qprime/mill_ui/blob/979a76f4f1cb341253ae5791076d0e036e53f209/tests/test_cli_integration.py). The valid profile exited `0` and wrote `profile-9.53mm.nc` and `part.pml.svg`. An out-of-bounds profile and a missing roundover tool each exited `3` and wrote the SVG, metrics, and machining summary with zero `.nc` outputs. All three runs had empty stdout. These captures establish the existing compile boundary. The fixed-Z compile is tracked in mill_ui #254.

The supervised Genmitsu plot and its controller setup evidence are tracked in [#8](https://github.com/qprime/sentinel-live/issues/8).
