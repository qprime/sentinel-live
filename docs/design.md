# Sentinel Live design

## What the application does

Sentinel Live coordinates the operator's CNC workflow from request to result. A conversational agent interprets the request as one of two inputs.

- **A part** → the agent writes PML → mill_ui compiles PML to G-code.
- **A machine command** → the agent selects an entry from the command list → SentinelSender runs it after Live checks its allowed-from state.

Interpretation is the only probabilistic step. Compiling, sending, and checking results are deterministic Python. G-code comes only from the mill_ui compiler.

Keep spoken replies short, ask one or two questions at a time, and prefer yes/no or a short list of choices. Put detail on screen and summarize changes to already confirmed state.

## Responsibilities

- The **operator** chooses the job and physical setup, establishes work zero with Sender, confirms the tool, material, and fixture clearance, and authorizes the operation.
- **Live** records the setup and checks early fit against the recorded facts. It presents the compiled result in context, binds approval to the exact revision and target, submits the approved job, and correlates the result with Sender's evidence.
- **Mill UI** resolves the design, plans the tool motion, validates the plan against its inputs, and produces the program and preview.
- **SentinelSender** admits requests against live machine state, owns controller communication and execution, and reports the observed result.

## Where to start

| Area | Start here |
| --- | --- |
| Operator workflow and shop state | [From material setup to run](#from-material-setup-to-run) · [Shop setup and early feasibility](#shop-setup-and-early-feasibility) |
| PML, compile results, and artifacts | [mill_ui CLI contract](#the-mill_ui-compile-contract) · [Pen plotting](#pen-plotting) |
| First plot handoff and evidence | [First plot integration contract](contracts/first-plot.md) |
| Job approval, command admission, and submission | [Pipeline](#the-pipeline-front-to-back) and [SentinelSender boundary](#how-live-sits-against-sentinelsender) |
| Controller results and job verification | [Verification](#what-7-compares) |
| Required guarantees and development workflow | [Invariants](invariants/README.md) and [repository instructions](../AGENTS.md) |

## How live sits against mill_ui

PML and G-code are mill_ui's formats. Live passes the agent's PML to the compiler, which reports malformed input. Live treats PML and G-code as the compiler's artifacts.

Compilation is a subprocess over the CLI.

Every system running live has mill_ui present and runnable.

## How Live sits against SentinelSender

SentinelSender owns streaming, hold and resume, checkpoint recovery, and controller state. Live runs on a Linux workstation and calls `sentinel-sender` over SSH for the Genmitsu. The Pi CLI talks to the Sender service through a private local socket. Live stages and verifies the approved program and blueprint on the Pi before dispatch. Simulation can use the same SSH boundary or a co-located Sender. See the [SentinelSender command contract](https://github.com/qprime/sentinel-sender/blob/main/docs/contracts/commands.md).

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
| — | Material layout preview | Render the compiled plot over the configured travel and usable material bounds | [#17](https://github.com/qprime/sentinel-live/issues/17) |
| — | Approve | Record approval of the exact reviewed artifacts, output mode, and target machine | Enforced at part submission in [#7](https://github.com/qprime/sentinel-live/issues/7). |
| — | Command list | Shared validation for direct machine commands | Packaged command names, arguments, allowed states, and completion evidence. |
| 6 | Send glue | Enforce part approval and command state requirements, then invoke SentinelSender | Part submission in [#7](https://github.com/qprime/sentinel-live/issues/7). [Homing](https://github.com/qprime/sentinel-live/issues/9), [jog and work zero](https://github.com/qprime/sentinel-live/issues/15). |
| 7 | Verify | Compare saved results against operation identity and terminal evidence | [#6](https://github.com/qprime/sentinel-live/issues/6) |

## What [7] compares

A **machine command** is verified against the command list's expected state
and position requirements using the matching terminal Sender operation. See
[direct command ownership](#ownership) for the evidence each command uses.

A **part** is verified against the terminal result for the approved and staged
`.nc` file. Sender counts sendable lines from that file. Live compares terminal
progress with that count and checks for a fresh `Idle` result with no alarm.
See the [first plot verification contract](contracts/first-plot.md#result-verification)
for the fields and failure cases.

The later form compares a controller motion trace against the planned path and requires trace export from grblsim.

Live owns these comparisons. It reads the command list or the mill_ui `.nc` artifact and correlates that expectation with the result reported by SentinelSender.

## Ownership

The agent and `sentinel-live command NAME --machine-id ID --socket PATH` use
the same [packaged command list](../src/sentinel_live/commands.toml). Live
validates the arguments before contacting Sender, then checks the target ID,
controller freshness, and allowed-from state. Sender checks admission again
at dispatch.

| Command | Live arguments | Pre-dispatch evidence | Terminal position evidence |
| --- | --- | --- | --- |
| `home` | None | `Idle` or `Alarm` | Verified machine reference and finite machine XYZ |
| `jog` | `--axis x\|y\|z` and finite, nonzero `--distance-mm` | `Idle`, verified machine reference, finite machine XYZ, and verified jog envelope | Verified machine reference and finite machine XYZ |
| `zero` | Explicit `--axis x\|y\|z\|all` | `Idle` | Finite work XYZ in the active work coordinate system |

A suspended Sender connection is readable for `home` when it reports a
current controller alarm. Sender owns homing, feed and travel limits, the jog
destination check, and work-zero readback. A single-axis zero applies only to
its selected axis. Sender confirms that axis at zero and leaves the other
offsets in place.

Live issues one request fenced to the observed Sender service ID. Home and
zero submit and poll by operation ID. Jog uses Sender's waiting CLI with
the explicit axis and signed distance, and keeps the originating connection
through the result. Jog requires a positive `--wait-seconds` because Sender
requests cancellation when that connection closes.

Live correlates the reply by service, request, command, and operation IDs.
Completion requires a matching machine ID, fresh `Idle`, no alarm, and the
position evidence in the table. Jog reports the requested axis and distance
plus Sender's `machine_position_mm`. Zero reports the axis selector and
Sender's `work_position_mm`. An accepted operation can remain `pending`.
Sender rejection or failure is preserved. An interrupted reply or incomplete
evidence yields `uncertain`. Live makes a fresh motion request only for an
explicit operator instruction.

The [Sender integration tests](../tests/test_sender_integration.py) exercise
marker touch-off and lift and the home-and-engraving sequence over a
pseudo-terminal. The [manual marker setup](../README.md#direct-machine-commands)
uses the same Live entry point.

## Shop setup and early feasibility

`ShopSetup` is a typed snapshot shared by the operator workflow and the early feasibility check. `read_setup` and `write_setup` load and atomically replace a session's local JSON file. Each fact has a `value`, a `source` of `operator`, `controller`, or `configuration`, and a `stale` flag. A missing or null fact is unknown. Use an empty list for a confirmed setup with zero fixtures.

- `machine` holds `machine_id` and machine-frame `bounds`.
- `stock` is the available XY `bounds` in work coordinates.
- `tool` holds `tool_id` and a `mode` of `mill` or `plot`.
- `work_zero` is the work origin expressed as `x_mm` and `y_mm` in machine coordinates.
- `fixtures` is a list of occupied XY bounds in work coordinates.

Each bounds record has `x_min_mm`, `y_min_mm`, `x_max_mm`, and `y_max_mm`. Update the record when the operator confirms a new setup or invalidates an observation. The first checker tests requested XY extent against stock, travel, and fixture bounds, and checks loaded-tool compatibility. An unspecified tool can use the confirmed compatible tool as an explicit assumption. The check provides an early answer for an XY request. Compilation and operator approval still apply before a program is submitted.

### Named work setups

A [named work setup](../src/sentinel_live/work_setup.py) stores a machine ID,
a measured G54 machine-frame XY origin, usable work-frame stock bounds, and
optional fixture keep-outs. The Live CLI keeps the records across sessions,
keyed by machine and name. Sender verifies the saved G54 XY after homing.
A match re-establishes verified XY for the session without a write or axis
motion. A mismatch reports both origins. The operator can explicitly request
a stationary restore if the material is still at the saved position. If the
material datum moved, establish and record the new XY zero. A changed XY
offset requires a fresh Z touch-off. The named record stores XY only.

On verified activation, Live can apply the stock, fixtures, and observed XY
to a shop snapshot for the same machine. When fixtures are unspecified,
their locations remain unknown in the updated snapshot.

### From material setup to run

The operator can prepare the material first or start by describing the part.
Both routes establish the work setup before compiling the job for the machine.

1. Choose the material and its usable bounds within the machine's travel. For
   new stock, confirm its dimensions, thickness when needed, and the datum
   for work XY zero. Live captures the origin from Sender after zero is set.
   A one-off setup can be saved for reuse. A full-area default is a saved
   setup whose usable material bounds the operator has established.
2. Establish or verify G54 XY. For a saved setup, confirm the material is at
   its saved location and activate it. Reuse an established work reference
   while the physical setup and Sender's verification stay valid. Touch off
   Z when the tool or surface changes or a fresh Z reference is needed.
   Confirm fixture clearance for the run.
3. Have Live compile through mill_ui and show the resulting placement on the
   material preview. For a pen plot, select the installed pen's tool ID and
   review its mark width, G54 entry, and working clearance with the layout.
4. Ask whether the setup is ready and the operator wants to run the revision
   shown. An affirmative answer to both authorizes submission of that
   revision. Live reports the Sender result.

[Approval and submission contract](contracts/first-plot.md#approval-and-submission)

## Material layout preview

A compile with `--shop-setup` or `--work-setup` requests a preview for the
registry machine selected with `--machine-registry` and `--machine-id`. An
explicit shop snapshot supplies machine-frame travel, work-frame usable
material bounds, and the work origin in machine coordinates. Live reports
missing or stale observations, or a machine identity mismatch, as
unavailable. A named work setup supplies its saved G54 origin and usable
bounds for that machine. Live uses the installation's verified generated
motion bounds in the catalog when recorded. It falls back to the selected
model's configured mill_ui XY travel and labels that outline accordingly.

Subtract the recorded origin from the machine-frame travel bounds. Draw
travel, usable material, and compiled pen marks with a common XY scale. The
millimeter grid occupies the usable material area. The origin marker and
positive X and Y arrows identify the work frame. The renderer reads
millimeter coordinates from the ordered polylines in the matching mill_ui
plot SVG. The SVG's group transform flips Y for standalone display. Live
projects those G54 coordinates with positive Y up and uses the reviewed
mark width. Each polyline is drawn as authored, including open ends and the
gaps between strokes.

Live saves a complete `preview.png` in the private compile revision
directory and reports one `preview` object in the compile result. For a
ready preview the object contains `outcome: "ready"` and its PNG path. For
unavailable geometry or setup it contains `outcome: "unavailable"`,
`png: null`, and a diagnostic. A failed compiler invocation also yields an
unavailable preview if preview was requested. The compile outcome still
describes the compiler and its review artifacts. Each recompile creates a
new revision and preview. Use the compiled SVG and program from that
revision, together with the pen review record, for job approval and submission.

The layout uses pen output. Top-down carve geometry can
use the layout once mill_ui provides geometry in the work coordinate
frame. [Renderer issue](https://github.com/qprime/sentinel-live/issues/17)

### Preview publication

On the Live workstation, `compile --publish-preview` shares the finished PNG
with `preview serve` through a local SQLite database. The operator or agent
enables publication for the compile intended for the shop display. Each
publishing compile reserves its turn before invoking Mill UI. The previous
frame is visible while the new compile runs. If the latest compile produces
an unavailable preview, Live clears the active frame. `preview clear` clears
it immediately and cancels any pending publication. An older compile that
finishes late reports `publication.outcome` as `superseded`.

Each update commits the whole frame and its content hash together. The
read-only `GET /preview.png` route returns `200` with `Content-Type: image/png`
and an `ETag`, `304` for a matching `If-None-Match`, or `204` if the display is
empty even when the request includes the previous tag. All three responses
include `Cache-Control: no-cache`. The viewer renders the returned image and
shows black on `204`. The active frame is preserved across server restarts.
[Viewer HTTP contract](https://github.com/qprime/sentinel-live-view/blob/main/docs/design.md#preview-http-contract) ·
[Preview publication issue](https://github.com/qprime/sentinel-live/issues/18)

## The mill_ui compile contract

The initial contract was checked against the compass rose recipe on August 11, 2026. The wrapper follows the [mill_ui CLI and exit codes](https://github.com/qprime/mill_ui/blob/dca691406e1c212331c1bc116a4c215dea5082b1/src/python/cli/mill.py#L638-L645).

**Invocation** (subprocess over the CLI):

```
python -m cli.mill --input <part>.pml.yml --out <dir>
```

Run from the mill_ui repository root with the interpreter that has Mill UI installed in editable mode and the native extension built. Follow the [Mill UI Quick Start](https://github.com/qprime/mill_ui/blob/main/README.md#quick-start) when setting up or updating the compiler environment.

Live passes the authored source with `--input` and a fresh directory in its jobs workspace with `--out`.

**Outputs, written as files into `<dir>`:**

- `{op}-{diameter}mm.nc` — one G-code file **per pass**. A part with multiple operations or tool sizes produces multiple `.nc` files.
- `{job}.svg` — the blueprint. This is what you approve before anything is sent.
- `metrics.json` — the plan summary, including design errors and warnings.

**Channels:** all human-facing output is stderr. stdout is clean.

**Accept a compile only when the process reports success and the expected artifacts were written by that invocation.** The current `cli.mill` uses exit code `1` for input, parse, or unexpected errors, `2` for CLI usage errors, and `3` for design errors. A design error can still leave artifacts on disk. A valid part submission requires exit code `0`, a non-empty `.nc` file, and the blueprint for review.

### Pen plotting

Live forwards `--plot --pen ID` for the selected installed pen and optional
`--plot-clearance MM`. Mill UI plans the strokes at design scale, marks at
work Z zero with the spindle off, and lifts to the compiled clearance for
transfers and at the end of the program. The configured pen supplies the
mark width. Mill UI writes one program, its scale SVG, and a versioned
review record. [Mill UI pen output](https://github.com/qprime/mill_ui/issues/258)

For a generated blueprint SVG, Live forwards the selected path ID to mill_ui. mill_ui accepts one closed outline at the blueprint's physical scale and uses the lower-left of its bounds as the plot origin. The resulting program and preview follow the same approval workflow. [Blueprint plotting issue](https://github.com/qprime/mill_ui/issues/255)

The operator establishes G54 XYZ, confirms the installed pen and physical
clearance, and approves the target, artifacts, and recorded entry and
clearance. Live submits them through Sender's managed marker command.
Sender checks live travel, moves from the current position to the first
stroke at clearance, lowers to work Z zero, and runs the program. Sender
returns raised to work X0 Y0 and Live verifies the return against the
approved plan. [Managed marker contract](contracts/first-plot.md#approval-and-submission)

Live requires the target machine profile at plot compile time. A local shop
registry resolves a physical machine ID into a pinned mill_ui profile.
Compile and approve legacy fixed-height plots again before submitting them.
[Machine selection contract](contracts/first-plot.md#machine-selection)

[Live pen integration](https://github.com/qprime/sentinel-live/issues/19)

## Open decisions

The [first plot integration contract](contracts/first-plot.md) proposes explicit compiler and workspace configuration, per-compile output, and a Pi-side Sender handoff. Issue [#4](https://github.com/qprime/sentinel-live/issues/4) tracks review of those choices.

**Multi-`.nc`-per-part → how a job reaches the sender.** mill_ui emits `.nc` files per milling pass and `sentinel-sender run` takes one file. Options include combining passes into one stream or submitting them in sequence with tool changes. Pen plots use one program per job.

## Integration dependencies

- **[6] Send glue** uses SentinelSender's machine commands and controller status. Job submission uses `sentinel-sender run FILE --json`. Confirm the installed CLI and service before integration.
- **[7] Verify** consumes SentinelSender's structured results. Confirm the fields for sent lines, final state, and alarms against the current contract when specifying verification.
- **Simulation** exercises managed pen submission and direct commands through Sender on an isolated GRBL pseudo-terminal.

## Build order

The [parent issue](https://github.com/qprime/sentinel-live/issues/1) tracks dependencies and verification evidence. Start the Python scaffold and integration contracts in parallel. The first milestone needs compile, approval, part submission, and result verification. The direct-command list and simulated homing scenario follow that first part path.

The feasibility check follows once shop state exists. Motion-trace comparison follows once the simulator can export a trace.

## Design references

- [Conversation extract on Sentinel and mill_ui Live](https://github.com/qprime/TenneCNC_LLC/blob/main/notes/conversation_extract_sentinal_and_millui_live.md)
- [Original SentinelSender specification](https://github.com/qprime/TenneCNC_LLC/blob/main/Domains/Manufacturing/Designs/sentinel_sender_v0_spec.md)
