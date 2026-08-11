# sentinel-live — top-level design

## What the application does

A person speaks intent. Claude interprets it into one of two things:

- **A part** → Claude writes PML → mill_ui compiles PML to G-code.
- **A machine command** → Claude looks it up in the command list → sentinel-send runs it.

Interpretation is the only probabilistic step. Compiling, sending, and checking results are deterministic Python. G-code comes only from the mill_ui compiler.

## How live sits against mill_ui

PML and G-code are mill_ui's formats. live carries PML from Claude to the compiler; a malformed file surfaces as mill_ui's parse error at compile time.

Compilation is a subprocess over the CLI.

Every system running live has mill_ui present and runnable.

## How live sits against sentinel-send

Sending mechanics are sentinel-send's: streaming a job to the controller,
holding and resuming it, recovering from a checkpoint, and reporting
controller state. live hands it a G-code file or a machine command and reads
what it prints.

Sending is a subprocess over the CLI.

Every system running live has sentinel-send present and runnable.

## The pipeline, front to back

```
person speaks
     │
     ▼
[1] interpret   Claude. The one probabilistic step. Reads the command list
                and shop state; emits PML (part) or selects a machine
                command. Not a module — this is Claude at runtime.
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
                          reads the command list; refuses a command
                          whose allowed-from states do not hold;
                          shells out to sentinel-send
                             │
                             ▼
                        [7] verify
                          part: lines sent vs. the plan
                          machine command: state vs. expected state
                             │
                             ▼
                        one printed line
```

Claude reads the printed line at the bottom to decide what is next.

Claude invokes live's send, and that call sits behind an ask-permission
entry in `.claude/settings.json`, so nothing is sent until you answer the
prompt. The entry lands with [6]. sentinel-send is handed a job and runs
it; approval happens before it is called.

## Components

| # | Component | What it is | Status |
|---|-----------|------------|--------|
| — | Project skeleton | `pyproject.toml` (penumbra-shaped), package layout, ruff/mypy-strict/pytest | Ready |
| 1 | Interpret | Claude at runtime — not a module to build. Becomes a real component the moment Claude Code stops being the shell | N/A |
| 2 | Feasibility check | Early coherence/setup/safety check at speak-time | Blocked — needs shop-state |
| 4 | Compile glue | Allocate the job directory, write Claude's PML into it, shell out to mill_ui, detect real success, return a typed result | Ready — contract pinned, jobs-workspace layout open |
| — | Approve | You open the blueprint SVG and say yes or no. Not a module — the ask-permission entry on live's send is what enforces it | N/A |
| — | Command list | The data file + loader (frozen dataclasses, construction-time validation, golden test) | Ready (structure); contents are CNC facts, authored with review |
| 6 | Send glue | Load the command list, refuse a command whose allowed-from states do not hold, then shell out to sentinel-send | Blocked — sender has no command path |
| 7 | Verify | Compare what ran against what was planned; print one line | Ready once [6] lands |

## What [7] compares

A **machine command** is verified against the command list's expected-state
field: the controller reports its state, and [7] checks it against the state the
list says that command should leave the machine in.

A **part** is verified against the `.nc` file that was sent. The first form
compares lines sent to the line count of that file, and requires no alarm and a
final state of `Idle`.

`metrics.json` reports the same line count one artifact further away, so [7]
reads the file that was streamed rather than a summary of it.

The later form diffs a controller motion trace against the planned path. That
one is blocked on trace export from grblsim.

live owns both comparisons because neither sibling holds both inputs. The
command list is live's data file and the `.nc` is mill_ui's output;
sentinel-send has neither. [7] reads the plan and reads the result.

## Ownership

Claude requests semantic operations. Deterministic components own controller
state, machine state, command validity, execution state, safety constraints,
telemetry truth, and verification results: they decide whether an operation is
valid, perform it, observe the result, and report what happened.

Claude reads the command list at interpretation so the conversation avoids
proposing something the machine can't do from its current state, and that read
is advisory. [6] reads the same list again after the boundary and refuses the
command if the allowed-from states do not hold. Both read the loaded list.

## The mill_ui compile contract (pinned)

Read from `cam/pipeline.py` and `cli/mill.py` on 2026-07-27; confirmed by compiling `docs/recipes/79_radial_compass_rose` on 2026-08-11.

**Invocation** (subprocess over the CLI):

```
python -m cli.mill --input <part>.pml.yml --out <dir>
```

Run with cwd at the mill_ui repo root — it is `python -m`, so the package must be importable — and with an interpreter that has mill_ui's dependencies.

**`--input` and `--out` are always explicit.** live passes both, pointing at its own jobs workspace. `--project` and `--recipe` resolve against directories inside the mill_ui repo.

**Outputs, written as files into `<dir>`:**

- `{op}-{diameter}mm.nc` — one G-code file **per pass**. A part with multiple operations or tool sizes produces multiple `.nc` files.
- `{job}.svg` — the blueprint. This is what you approve before anything is sent.
- `metrics.json` — the plan summary. Nothing in v1 reads it.

**Channels:** all human-facing output is stderr. stdout is clean.

**Success is not the exit code.** `cli.mill` exits non-zero only on a PML parse error or an unhandled exception. Validation failures (overlap, depth, bounds, clearance, keepout, machine-fit) are collected into `result.errors`, printed to stderr, and the process **exits 0 with no `.nc` files** — on a constraint error the pipeline returns an empty gcode set, so nothing is written. Three outcomes live must distinguish:

1. Parse/crash — exit 1.
2. Validation failed — exit 0, errors on stderr, no `.nc` files.
3. Clean compile — exit 0, `.nc` files written.

The success check is **a non-empty `.nc` file exists**.

## Open decisions

**Jobs-workspace layout (needed for [4]).** Where written PML and compiled output live on disk — directory structure, naming, whether one job is one directory. Decide when speccing the compile glue.

**Locating mill_ui (needed for [4]).** The compile subprocess needs mill_ui's repo root as cwd and an interpreter carrying its dependencies. Whether that is a path constant, an environment variable, or a real install is open; the environment is guaranteed to have mill_ui present and runnable either way.

**Multi-`.nc`-per-part → how a job reaches the sender.** A part compiles to one `.nc` file per tool; `sentinel-send run` takes one `job.nc`. Either concatenate passes into one stream or send them in sequence with tool-changes between. This is a sender streaming concern. A single-tool part produces a single `.nc`, so the decision does not arise until a second tool is in play.

## Blocked on sibling projects

Work that lands in a sibling repo before live can use it.

- **[6] Send glue, machine commands** — sentinel-send exposes only `run job.nc`; `pause`/`resume`/`status`/`recover` are stubs. Running a machine command (home, unlock) has no path. This blocks the machine-command half of the pipeline; a part reaches the controller today through `run`.
- **[6] Send glue, controller state** — refusing a command whose allowed-from states do not hold requires reading the controller's state, and `status` is a stub. The machine-command path has to report state.
- **[7] Verify, first form** — `_cmd_run` prints a five-line human block under `--quiet` and sets no exit code, so a job that alarms exits 0. [7] needs lines-sent, final state, and alarm as a stable result.
- **[7] Verify, later form** — diffing a motion trace against the planned path needs a trace. grblsim tracks motion in `position.py` but does not export it.
- **Jog** — grblsim has no `$J=` handler; `SYSTEM_COMMANDS` covers `$X`, `$H`, `$$`, `$I`. Homing works today, so this blocks jog and nothing else.

## Build order

1. **Project skeleton** — prerequisite for everything.
2. **Compile glue** — depends on skeleton. Pinned contract; resolve the jobs-workspace layout first.
3. **Command list** — depends on skeleton. Structure and loader; independent of the compile glue.
4. **Send glue** — depends on the command list and on sentinel-send's machine-command path.
5. **Verify, first form** — depends on send glue, the command list, and a stable result from `sentinel-send run`.

The feasibility check follows once shop state exists. [7]'s later form follows
once grblsim exports a trace.
