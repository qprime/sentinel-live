# Sentinel Live

**Talk to your CNC machine through Claude Code — and trust the verdict, not the motion.**

Sentinel Live is the conversational intent layer of the Sentinel CNC family: it turns a spoken or typed request into either reviewable machining intent or a closed-vocabulary machine verb, runs it through a deterministic compile-and-dispatch pipeline against a simulator, and prints back a terse one-line verdict you can trust without watching the machine move.

The angle: Claude interprets, but Claude never emits G-code. Interpretation is the only probabilistic step; everything downstream is deterministic, verifiable, and re-derivable. Trust comes from diffing the simulator's motion trace against a planned path — not from being in the room.

## What this is

Claude Code is the voice interface for now. Voice capture is your OS's dictation; speech understanding is Claude. This project owns everything that turns a general-purpose Claude into a disciplined shop interface, and it draws a hard line between the probabilistic front (interpretation) and the deterministic back (compile, dispatch, verify).

Intent flows through exactly two channels, and nothing crosses between them:

**Part intent** — Claude interprets speech into PML (mill_ui's Panel Markup Language), written as a reviewable file in a jobs workspace. The mill_ui compiler — an external dependency, unchanged by this project — turns that PML into validated G-code plus a planned path and metrics. SentinelSender (a sibling project) streams the resulting `.nc` to the controller: grblsim over TCP during development, the real Genmitsu 4040-PRO / SLB-EXT board later.

**Machine verbs** — Claude interprets commands like "home the machine" or "jog X ten millimeters" into a closed vocabulary. Each verb is an entry in a declarative command table carrying its wire form, class (realtime / system / jog / stream), the machine states it is allowed from, and the state it should leave the machine in. Verbs execute via `sentinel-send` CLI invocations.

The load-bearing pieces this project provides:

- **The jobs workspace** — the layout where authored PML and compiled artifacts (`.nc`, plan metrics) land, source kept separable from compiled output.
- **The command table** — the YAML that defines the machine-verb vocabulary. It is data, not code, and it is the single source of truth read identically at interpretation, verification, and dispatch.
- **Deterministic glue scripts** — PML → mill_ui compile → `.nc` + plan artifact → `sentinel-send` run against the sim.
- **The trace-verification verdict module** — diffs the simulator's motion trace against mill_ui's planned path (end position within tolerance, per-segment endpoints, no alarms, clean state transitions) and prints a one-line verdict, e.g. `homed; ran 42 segments; end pos matches plan delta<0.001; no alarms; 38.2s sim time`.
- **The stdout contract** — every component prints terse, machine-readable results; Claude closes the feedback loop by reading tool output. There are no sockets and no push infrastructure until a future coordinator daemon exists.
- **Dialog-discipline skills** (`.claude/commands`) — encode how the conversation runs: at most one or two blocking questions at a time, prefer closed-choice questions, keep spoken output short, summarize deltas rather than everything, never repeat already-confirmed state.

The short-term goal is small and concrete: lie in bed, say "draw a 100mm line" or "home the machine," and get a trustworthy verdict line back from the simulator as fast as possible. Terminal-first, non-visual. A live web view, when it comes, is a pure observer bolted onto telemetry — never part of the trust path.

## The command table and the boundary

Two commitments hold the project together.

**The probabilistic/deterministic boundary.** Claude interprets speech into a PML file or a machine verb. Nothing downstream of that boundary is anything but deterministic, and only the mill_ui compiler ever turns PML into G-code. A design that lets Claude touch G-code, or that adds AI logic after interpretation, is a topology violation, not a local edit.

**The command table as single source of truth.** The machine-verb vocabulary lives in one YAML table. Each entry's wire form, class, allowed-from states, and expected resulting state are consumed identically at three points — when Claude interprets a verb, when the verdict module verifies the resulting state, and when `sentinel-send` dispatches it. A verb's properties are never hard-coded anywhere else; a second reader that interprets an entry differently from the others is a drift bug. The PML file plays the analogous role for the part-intent channel: it is the contract between this project and mill_ui, and this project never reaches into mill_ui's internals.

## How to use

Sentinel Live is engaged through Claude Code, driven by the personas in `.claude/commands/`. You launch an agent inside the project tree, speak or type an intent, and read the verdict it prints back.

The agent personas available:

| Persona | Use it for |
|---------|-----------|
| `architect` | Shaping the interaction design, the channels, and the boundaries before code |
| `engineer` | Implementing glue, the verdict module, and command-table changes |
| `debug` | Diagnosing a wrong or missing verdict against recorded traces |
| `spec` | Writing a change spec that names its intent channel and boundary |
| `review` | Reviewing a branch against the boundary and command-table invariants |

A typical session runs the deterministic pipeline against grblsim and reads back one line. Conceptually:

```bash
# A part-intent run: authored PML → mill_ui compile → sentinel-send → verdict
python -m sentinel_live.run jobs/line_100mm/part.pml
# → homed; ran 42 segments; end pos matches plan delta<0.001; no alarms; 38.2s sim time

# A machine verb: interpreted, checked against the command table, dispatched
python -m sentinel_live.verb "home the machine"
# → homed; state idle→home→idle; no alarms; 4.1s sim time
```

grblsim (the Sentinel/sim sibling) must be listening over TCP; `sentinel-send` (SentinelSender) provides the CLI that streams to it. Verification is terminal-first and non-visual: the verdict line and the plan-vs-trace diff are the ground truth, not watching the machine.

## Structure

The project is at its seed stage; the layout it grows into:

```
live/
├── CLAUDE.md                  # agent-facing project rules
├── .forge/manifest.yaml       # forge manifest — patterns, domains, commands
├── .claude/commands/          # dialog-discipline skills and personas
├── docs/                      # invariant contracts governing the channels
├── command_table.yaml         # machine-verb vocabulary — single source of truth
├── jobs/                      # jobs workspace: authored PML + compiled .nc + plan
├── src/sentinel_live/         # deterministic glue, dispatch, trace-verdict module
└── tests/                     # trace fixtures + command-table validation
```

The command table is the single source of truth for machine verbs. The jobs workspace keeps authored PML and compiled artifacts separable and re-derivable. The verdict module is where trust is established — it is the one place the sim's motion trace and mill_ui's plan artifact are compared.

## Scope boundaries

| In scope | Out of scope |
|----------|--------------|
| Interpreting speech into a reviewable PML file or a machine verb | Emitting or hand-editing G-code (mill_ui owns codegen; Claude never touches it) |
| The machine-verb vocabulary and its wire forms (command table) | Verbs outside the table's closed vocabulary |
| Deterministic glue: PML → mill_ui compile → `sentinel-send` run | The PML → G-code compiler itself (external: mill_ui, unchanged) |
| Streaming to grblsim over TCP via `sentinel-send` | Owning the controller connection or push telemetry (future coordinator daemon) |
| A terse, non-visual trace-verification verdict | A live web view or motion visualization (future pure-observer) |
| Terminal-first conversational intent, worn in through real use | Early feasibility modeling, shop-state sessions, projection on stock (future Mill_UI Live) |

## Requirements

- Python 3.11+
- Minimal dependencies by design
- Sibling projects at runtime: mill_ui (PML compiler), SentinelSender (`sentinel-send` CLI), grblsim (TCP simulator)
- See [pyproject.toml](pyproject.toml) for the full dependency list

## License

Copyright © 2026 Sean Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.
