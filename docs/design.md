# Sentinel Live design

## What the application does

A conversational agent interprets an operator's request as one of two inputs.

- **A part** → the agent writes PML → mill_ui compiles PML to G-code.
- **A machine command** → the agent selects an entry from the command list → SentinelSender runs it after Live checks its allowed-from state.

Interpretation is the only probabilistic step. Compiling, sending, and checking results are deterministic Python. G-code comes only from the mill_ui compiler.

Keep spoken replies short, ask one or two questions at a time, and prefer yes/no or a short list of choices. Put detail on screen and summarize changes to already confirmed state.

Shop state persists across the session and records the machine, stock, tool, work zero, and fixtures. The early feasibility check evaluates whether a request is coherent, fits the setup, and is safe. Its planned outcomes are feasible, feasible with assumptions, needs a question, and infeasible. The PML handed to mill_ui describes the grounded request.

## Where to start

| Area | Start here |
| --- | --- |
| Request interpretation, feasibility, and shop state | [Pipeline](#the-pipeline-front-to-back) · [Shop setup](#shop-setup-and-early-feasibility) |
| PML, compile results, and artifacts | [mill_ui CLI contract](#the-mill_ui-compile-contract) · [Fixed-Z plotting](#fixed-z-plotting) |
| First plot handoff and evidence | [First plot integration contract](contracts/first-plot.md) |
| Job approval, command admission, and submission | [Pipeline](#the-pipeline-front-to-back) and [SentinelSender boundary](#how-live-sits-against-sentinelsender) |
| Controller results and job verification | [Verification](#what-7-compares) |
| Required guarantees and development workflow | [Invariants](invariants/README.md) and [repository instructions](../AGENTS.md) |

## How live sits against mill_ui

PML and G-code are mill_ui's formats. Live passes the agent's PML to the compiler, which reports malformed input. Live treats PML and G-code as the compiler's artifacts.

Compilation is a subprocess over the CLI.

Every system running live has mill_ui present and runnable.

## How Live sits against SentinelSender

SentinelSender owns streaming, hold and resume, checkpoint recovery, and controller state. Live runs on a Linux workstation and calls `sentinel-sender` over SSH for the Genmitsu. The Pi CLI talks to the Sender service through a private local socket. Live stages and verifies the approved program and blueprint on the Pi before dispatch. Simulation can use the same SSH boundary or a co-located Sender. See the [SentinelSender command contract](https://github.com/qprime/SentinelSender/blob/main/docs/contracts/commands.md).

## The pipeline, front to back

```
person speaks
     │
     ▼
[1] interpret   The conversational agent reads the command list and shop
                state, then emits PML or selects a machine command.
     │
     ├──────── part                       machine command ────────┐
     │                                                            │
═════╪══════════════ deterministic boundary ══════════════════════╪═════
     │                                                            │
     ▼                                                            │
[2] feasibility check                                             │
     coherent? fits the setup? safe? runs at speak-time.          │
     │                                                            │
     ▼                                                            │
[3] PML file                                                      │
     written to the jobs workspace                                │
     │                                                            │
     ▼                                                            │
[4] compile                                                       │
     mill_ui CLI → .nc files + blueprint SVG                      │
     │                                                            │
     ▼                                                            │
[5] G-code and blueprint on disk                                  │
     │                                                            │
     ▼                                                            │
approve         you open the blueprint SVG. Yes sends. No returns │
                to [1], which writes revised PML and runs again.  │
     │                                                            │
     └────────────────► [6] send ◄────────────────────────────────┘
                          uses the command list and checks applicable
                          allowed-from states before execution
                          invokes the SentinelSender CLI
                             │
                             ▼
                        [7] verify
                          part: lines sent vs. the plan
                          machine command: state vs. expected state
                             │
                             ▼
                        one printed line
```

The agent reads the printed result line to decide what to do next.

The operator explicitly approves the compiled blueprint before Live can submit its part job to SentinelSender. Declining returns to interpretation. A revised compile requires fresh approval. The [review and submission contract](contracts/first-plot.md#approval-and-submission) defines how the operator approves the exact reviewed artifacts and how Live stages and verifies the job.

## Components

| # | Component | What it is | Status |
| --- | --- | --- | --- |
| — | Project skeleton | `pyproject.toml`, package layout, Ruff, strict mypy, pytest | [#5](https://github.com/qprime/sentinel-live/issues/5) |
| 1 | Interpret | The conversational agent supplies PML or selects a machine command | Provided by the agent host |
| 2 | Feasibility check | Check requested XY bounds against a saved shop setup | [#11](https://github.com/qprime/sentinel-live/issues/11) |
| 4 | Compile glue | Allocate a revision workspace, invoke mill_ui, and return its artifacts or diagnostics | [#2](https://github.com/qprime/sentinel-live/issues/2) |
| — | Approve | Record approval of the exact reviewed artifacts, output mode, and target machine | Enforced at part submission in [#7](https://github.com/qprime/sentinel-live/issues/7). |
| — | Command list | Shared data file and validation for the first direct command | Live uses the packaged list for eligibility and homing dispatch. [#9](https://github.com/qprime/sentinel-live/issues/9) |
| 6 | Send glue | Enforce part approval and command state requirements, then invoke SentinelSender | Part submission in [#7](https://github.com/qprime/sentinel-live/issues/7). Direct homing in [#9](https://github.com/qprime/sentinel-live/issues/9). |
| 7 | Verify | Compare saved results against operation identity and terminal evidence | [#6](https://github.com/qprime/sentinel-live/issues/6) |

## What [7] compares

A **machine command** is verified against the command list's expected-state
field: the controller reports its state, and [7] checks it against the state the
list says that command should leave the machine in.

A **part** is verified against the terminal result for the approved and staged
`.nc` file. Sender counts sendable lines from that file. Live compares terminal
progress with that count and checks for a fresh `Idle` result with no alarm.
See the [first plot verification contract](contracts/first-plot.md#result-verification)
for the fields and failure cases.

The later form compares a controller motion trace against the planned path and requires trace export from grblsim.

Live owns these comparisons. It reads the command list or the mill_ui `.nc` artifact and correlates that expectation with the result reported by SentinelSender.

## Ownership

The agent requests semantic operations. Deterministic components own controller
state, machine state, command validity, execution state, safety constraints,
telemetry truth, and verification results: they decide whether an operation is
valid, perform it, observe the result, and report what happened.

The agent uses the packaged command list when interpreting an explicit
operator request. `sentinel-live command NAME --machine-id ID --socket PATH`
resolves that name against the same validated list. Live reads Sender status
and checks the target ID, controller freshness, and allowed-from state.
Sender's suspended connection for a current controller alarm counts as
reachable when the command allows `Alarm`. Sender checks admission again at
dispatch.

Live issues one request bound to the observed Sender service ID and reads
the result of that operation. The `command` result reports the machine,
service, request and operation IDs when available, plus observed controller
state and alarm. For `home`, completion requires fresh `Idle`, a verified
machine reference with finite XYZ position, and no alarm. Explicit rejection
or failure is preserved. An interrupted reply or incomplete evidence yields
an uncertain result. Live makes a fresh motion request only for an explicit
operator instruction. The simulated home-and-engraving scenario verifies
the direct and approved part paths in order. [Issue #9](https://github.com/qprime/sentinel-live/issues/9)

## Shop setup and early feasibility

`ShopSetup` is a typed snapshot shared by the operator workflow and the early feasibility check. `read_setup` and `write_setup` load and atomically replace a session's local JSON file. Each fact has a `value`, a `source` of `operator`, `controller`, or `configuration`, and a `stale` flag. A missing or null fact is unknown. Use an empty list for a confirmed setup with zero fixtures.

- `machine` holds `machine_id` and machine-frame `bounds`.
- `stock` is the available XY `bounds` in work coordinates.
- `tool` holds `tool_id` and a `mode` of `mill` or `plot`.
- `work_zero` is the work origin expressed as `x_mm` and `y_mm` in machine coordinates.
- `fixtures` is a list of occupied XY bounds in work coordinates.

Each bounds record has `x_min_mm`, `y_min_mm`, `x_max_mm`, and `y_max_mm`. Update the record when the operator confirms a new setup or invalidates an observation. The first checker tests requested XY extent against stock, travel, and fixture bounds, and checks loaded-tool compatibility. An unspecified tool can use the confirmed compatible tool as an explicit assumption. The check provides an early answer for an XY request. Compilation and operator approval still apply before a program is submitted.

## The mill_ui compile contract

The initial contract was checked against the compass rose recipe on August 11, 2026. The wrapper follows the current [mill_ui CLI and exit codes](https://github.com/qprime/mill_ui/blob/main/cli/mill.py#L487-L505).

**Invocation** (subprocess over the CLI):

```
python -m cli.mill --input <part>.pml.yml --out <dir>
```

Run with cwd at the mill_ui repo root — it is `python -m`, so the package must be importable — and with an interpreter that has mill_ui's dependencies.

**`--input` and `--out` are always explicit.** live passes both, pointing at its own jobs workspace. `--project` and `--recipe` resolve against directories inside the mill_ui repo.

**Outputs, written as files into `<dir>`:**

- `{op}-{diameter}mm.nc` — one G-code file **per pass**. A part with multiple operations or tool sizes produces multiple `.nc` files.
- `{job}.svg` — the blueprint. This is what you approve before anything is sent.
- `metrics.json` — the plan summary, including design errors and warnings.

**Channels:** all human-facing output is stderr. stdout is clean.

**Accept a compile only when the process reports success and the expected artifacts were written by that invocation.** The current `cli.mill` uses exit code `1` for input, parse, or unexpected errors, `2` for CLI usage errors, and `3` for design errors. A design error can still leave artifacts on disk. A valid part submission requires exit code `0`, a non-empty `.nc` file, and the blueprint for review.

### Fixed-Z plotting

Live passes an explicit plot-output choice to mill_ui when compiling the existing PML. The first version accepts one continuous contour and emits one XY program and a matching SVG preview. The tip follows the design curve on centerline at the design's XY dimensions. An optional stroke width, defaulting to 1.0 mm, controls the preview stroke centered on the curve. The motion path stays identical across stroke widths.

For a generated blueprint SVG, Live forwards the selected path ID to mill_ui. mill_ui accepts one closed outline at the blueprint's physical scale and uses the lower-left of its bounds as the plot origin. The resulting program and preview follow the same approval workflow. [Blueprint plotting issue](https://github.com/qprime/mill_ui/issues/255)

The operator sets the tip height and positions the tip at the contour start before running. The plot program commands zero Z moves, spindle starts, homing, or parking moves. A request that mill_ui cannot compile in plot mode returns an error before approval. Live uses the same approval, submission, and verification steps as for other part requests.

Live requires the target machine profile at plot compile time so mill_ui validates the contour against its XY envelope. A local shop registry resolves a physical machine ID into a pinned mill_ui profile. The [machine selection contract](contracts/first-plot.md#machine-selection) records how the profile travels from compilation into approval.

[Upstream mill_ui plot output](https://github.com/qprime/mill_ui/issues/254) owns the CLI and G-code contract. The [Live integration contract](https://github.com/qprime/sentinel-live/issues/4) records the supported invocation once available, and the [first plot ticket](https://github.com/qprime/sentinel-live/issues/8) owns the end-to-end check.

## Open decisions

The [first plot integration contract](contracts/first-plot.md) proposes explicit compiler and workspace configuration, per-compile output, and a Pi-side Sender handoff. Issue [#4](https://github.com/qprime/sentinel-live/issues/4) tracks review of those choices.

**Multi-`.nc`-per-part → how a job reaches the sender.** mill_ui emits `.nc` files per pass and `sentinel-sender run` takes one file. Options include combining passes into one stream or submitting them in sequence with tool changes. The first fixed-Z plot uses one contour and one file.

## Integration dependencies

- **[6] Send glue** uses SentinelSender's machine commands and controller status. Job submission uses `sentinel-sender run FILE --json`. Confirm the installed CLI and service before integration.
- **[7] Verify** consumes SentinelSender's structured results. Confirm the fields for sent lines, final state, and alarms against the current contract when specifying verification.
- **Simulation** exercises fixed-Z part submission first. The follow-on direct-command scenario also needs homing and status. Check the simulator revision for `$J=` support before exercising jog and for trace export before implementing the later verification stage.

## Build order

The [parent issue](https://github.com/qprime/sentinel-live/issues/1) tracks dependencies and verification evidence. Start the Python scaffold and integration contracts in parallel. The first milestone needs compile, approval, part submission, and result verification. The direct-command list and simulated homing scenario follow that first part path.

The feasibility check follows once shop state exists. Motion-trace comparison follows once the simulator can export a trace.

## Design references

- [Conversation extract on Sentinel and mill_ui Live](https://github.com/qprime/TenneCNC_LLC/blob/main/notes/conversation_extract_sentinal_and_millui_live.md)
- [Original SentinelSender specification](https://github.com/qprime/TenneCNC_LLC/blob/main/Domains/Manufacturing/Designs/sentinel_sender_v0_spec.md)
