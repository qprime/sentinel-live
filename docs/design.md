# sentinel-live — top-level design

The reference map for building sentinel-live. Names the components front-to-back, states what each depends on, and marks what is ready to build versus blocked. Issues are cut from this document; when a decision is made, update this document and the issue together.

## What the application does

A person speaks intent. Claude interprets it into one of two things:

- **A part** → Claude writes PML → mill_ui compiles PML to G-code.
- **A machine command** → Claude looks it up in the command list → sentinel-send runs it.

Interpretation is the only probabilistic step. Compiling, sending, and checking results are deterministic Python. Claude never writes G-code; it comes only from the mill_ui compiler.

## The pipeline, front to back

```
person speaks
     │
     ▼
① interpret     Claude. The one probabilistic step. Reads the command list
                and shop state; emits PML (part) or selects a machine
                command. Not a module — this is Claude at runtime.
     │
     ├──────── part                       machine command ────────┐
     │                                                            │
═════╪══════════════ deterministic boundary ══════════════════════╪═════
     │                                                            │
     ▼                                                            │
② feasibility check                                               │
     coherent? fits the setup? safe? runs at speak-time.           │
     │                                                            │
     ▼                                                            │
③ PML file                                                        │
     written to the jobs workspace                                │
     │                                                            │
     ▼                                                            │
④ compile                                                         │
     python -m cli.mill → .nc files + metrics.json                 │
     │                                                            │
     ▼                                                            │
⑤ G-code on disk                                                  │
     │                                                            │
     └────────────────► ⑥ send ◄─────────────────────────────────┘
                          reads the command list; refuses a command
                          whose allowed-from states do not hold;
                          shells out to sentinel-send
                             │
                             ▼
                        ⑦ verify
                          part: lines sent vs. the plan
                          machine command: state vs. expected state
                             │
                             ▼
                        one printed line
```

Everything below the boundary is deterministic. Claude reads the printed
line at the bottom to decide what is next; it does not re-enter the pipeline.

## Components

| # | Component | What it is | Status |
|---|-----------|------------|--------|
| — | Project skeleton | `pyproject.toml` (penumbra-shaped), package layout, ruff/mypy-strict/pytest | Ready |
| ① | Interpret | Claude at runtime — not a module to build. Becomes a real component the moment Claude Code stops being the shell | N/A |
| ② | Feasibility check | Early coherence/setup/safety check at speak-time | Blocked — needs shop-state |
| ③ | PML writer | Write interpreted PML to a reviewable jobs-workspace file | Ready, one open decision |
| ④ | Compile glue | Shell out to mill_ui; detect real success; return a typed result | Ready — contract pinned |
| — | Command list | The data file + loader (frozen dataclasses, construction-time validation, golden test) | Ready (structure); contents are CNC facts, authored with review |
| ⑥ | Send glue | Load the command list, refuse a command whose allowed-from states do not hold, then shell out to sentinel-send | Blocked — sender has no command path |
| ⑦ | Verify | Compare what ran against what was planned; print one line | Ready once ⑥ lands |

## What ⑦ compares

Verification takes the shape of whichever input ran, mirroring the two kinds of
input that structure everything else.

A **machine command** is verified against the command list's expected-state
field: the controller reports its state, and ⑦ checks it against the state the
list says that command should leave the machine in. This is the first component
to read that field.

A **part** is verified against `metrics.json`. The first form compares lines
sent to `output_size.files.{name}.lines`, which is an exact count per `.nc`
file, and requires no alarm and a final state of `Idle`. It catches a run that
never started, stopped early, or alarmed. It does not catch a run that took a
wrong path and still finished, so path fidelity in this form rests on the
blueprint SVG and the finished part.

The later form diffs a controller motion trace against the planned path. That
one is blocked on trace export from grblsim.

live owns both comparisons because neither sibling holds both inputs. The
command list is live's data file and `metrics.json` is mill_ui's artifact;
sentinel-send has neither. ⑦ reads the plan and reads the result. It never
computes an expected position of its own — a comparator that predicts rather
than reads has become a second motion model, and two motion models disagree.

## What the conversational layer does not own

Claude requests semantic operations. It does not own controller state, machine
state, command validity, execution state, safety constraints, telemetry truth,
or verification results. Deterministic components decide whether an operation
is valid, perform it, observe the result, and report what happened.

Command validity is where this rule does work. Claude reads the command list at
interpretation so the conversation avoids proposing something the machine can't
do from its current state, and that read is advisory. ⑥ reads the same list
again after the boundary and refuses the command if the allowed-from states do
not hold. The enforcing read is the authoritative one. Both read the loaded
list; neither copies a command's facts anywhere else.

`CLAUDE.md` states the same boundary in agent-instruction voice. This section
states it in component voice. One statement per audience, not duplicated.

## The mill_ui compile contract (pinned)

Read from `cam/pipeline.py` and `cli/mill.py` on 2026-07-27. Confirm by running one recipe before writing glue.

**Invocation** (subprocess; live is glue over the CLI, never an importer):

```
python -m cli.mill --input <part>.pml.yml --out <dir>
```

Run with cwd at the mill_ui repo root — it is `python -m`, so the package must be importable. The compile glue hardcodes this location as a module constant: `Path(__file__).resolve().parents[3] / "mill_ui"`, i.e. `../mill_ui` from the live root (`~/Code/mill_ui`).

**Outputs, written as files into `<dir>`:**

- `{op}-{diameter}mm.nc` — one G-code file **per pass**. A part with multiple operations or tool sizes produces multiple `.nc` files.
- `{job}.svg` — the blueprint (the human-review artifact).
- `metrics.json` — the plan summary: `timing`, `constraint_audit`, `complexity` (move counts, rapid ratio), `fidelity` (tool_changes, per-pass name/diameter/move_count), `output_size` (bytes, lines, per-file).

**Channels:** all human-facing output is stderr. stdout is clean.

**Success is not the exit code.** `cli.mill` exits non-zero only on a PML parse error or an unhandled exception. Validation failures (overlap, depth, bounds, clearance, keepout, machine-fit) are collected into `result.errors`, printed to stderr, and the process **exits 0 with empty or absent `.nc` files**. Three outcomes live must distinguish:

1. Parse/crash — exit 1.
2. Validation failed — exit 0, errors on stderr, `.nc` files empty or absent.
3. Clean compile — exit 0, `.nc` files written, `metrics.json` with no constraint failures.

The success check is **`.nc` files written AND `metrics.json` shows no constraint failures** — never exit code alone.

## Open decisions

**Jobs-workspace layout (blocks nothing, needed for ③ and ④).** Where written PML and compiled output live on disk — directory structure, naming, whether one job is one directory. Decide when speccing the PML writer.

**Multi-`.nc`-per-part → how a job reaches the sender.** A part compiles to one `.nc` file per tool; `sentinel-send run` takes one `job.nc`. Either concatenate passes into one stream or send them in sequence with tool-changes between. This is a sender streaming concern, not a compile concern. A single-tool part produces a single `.nc`, so the decision does not arise until a second tool is in play.

**Voice capture is out of scope.** The interface is Claude Code, and speech reaches it by dictation. Push-to-talk is a microphone problem, addable later without touching the boundary — the transcript enters ① as the utterance, unprocessed. Nothing deterministic sits between speech and interpretation, because a transcript normalizer would be a second interpreter competing with the first.

## Blocked on sibling projects

These are not sentinel-live issues yet. Each needs a prerequisite filed against the owning project first.

- **⑥ Send glue** — sentinel-send exposes only `run job.nc`; `pause`/`resume`/`status`/`recover` are stubs. Running a machine command (home, unlock) has no path. Prerequisite: a machine-command execution path filed against sentinel-send. This is the only prerequisite between the current state and a part cut end to end.
- **⑦ Verify, later form** — diffing a motion trace against the planned path needs a trace. grblsim tracks motion in `position.py` but does not export it. Prerequisite: trace export filed against grblsim. The first form needs nothing that does not exist.
- **Jog** — grblsim has no `$J=` handler; `SYSTEM_COMMANDS` covers `$X`, `$H`, `$$`, `$I`. Prerequisite: a jog handler filed against grblsim. Homing works today, so this blocks jog and nothing else.

## Build order

1. **Project skeleton** — prerequisite for everything.
2. **Compile glue** — depends on skeleton. Pinned contract, no blockers.
3. **Command list** — depends on skeleton. Structure and loader; independent of the compile glue.
4. **PML writer** — depends on skeleton; resolve the jobs-workspace decision first.
5. **Send glue** — depends on the command list and on sentinel-send's machine-command path.
6. **Verify, first form** — depends on send glue, the command list, and `metrics.json`.

The feasibility check follows once shop state exists. ⑦'s later form follows
once grblsim exports a trace.
