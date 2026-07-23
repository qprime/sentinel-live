# sentinel-live

**Speak to Claude; get a trustworthy verdict line back from your CNC machine.**

sentinel-live is the conversational intent layer of the Sentinel CNC family. It turns a general-purpose Claude into a disciplined shop interface: you say "draw a 100mm line" or "home the machine," Claude interprets the intent, a deterministic pipeline compiles and dispatches it to a simulator (a real board later), and a one-line trace verdict tells you exactly what happened. Interpretation is the only probabilistic step; everything after it is deterministic, and Claude never emits G-code.

## What this is

sentinel-live owns the *vocabulary and the dialog* of intent-driven machining, not the machining itself. It is glue: the transforms it drives — compiling part intent to G-code, streaming G-code to a controller, executing that G-code — belong to sibling projects. What lives here is everything that turns loose natural language into a disciplined, verifiable machine action.

Intent flows through exactly two channels:

1. **Part intent → PML.** Claude interprets speech into [PML](#vocabulary) — mill_ui's Panel Markup Language — written as a reviewable file in the jobs workspace. The mill_ui compiler (an external dependency, unchanged) turns that PML into validated G-code plus a planned path and metrics. sentinel-send streams the G-code to the controller.

2. **Machine verbs → the command table.** Claude interprets commands like "home the machine" or "jog X ten millimeters" into a closed vocabulary defined by a declarative command table. Each verb carries its wire form, its class (realtime / system / jog / stream), the machine states it is allowed from, and the state it should leave the machine in. The table is data — the single source of truth read at interpretation, verification, and dispatch. Verbs execute via sentinel-send CLI invocations.

The design principle underneath both channels is a strict separation of probabilistic and deterministic code. Detecting *what the person wants* is where AI belongs; **doing** it — compiling, dispatching, verifying — is deterministic Python that produces the same result every time. Claude closes the feedback loop the same way a person would at a terminal: it reads the result each component prints and reacts to it.

### The trace verdict

Trust comes from the verdict, not from watching the machine. After a run, a verification module diffs the simulator's motion trace against mill_ui's planned path — end position within tolerance, per-segment endpoints, absence of alarms, clean state transitions — and prints a single terse line:

```
homed; ran 42 segments; end pos matches plan delta<0.001; no alarms; 38.2s sim time
```

This is deterministic verification, not judgment: plain Python over two artifacts (the trace and the plan), never an LLM asked whether the run "looked right." The short-term goal is exactly this — lie in bed, say the thing, and get a verdict line back from the simulator as fast as possible. Terminal-first, non-visual, trustworthy.

## Core representation and framework discipline

Two commitments hold the project together.

**The command table is the machine-verb contract.** Every machine verb is defined once, in a declarative YAML table loaded into frozen dataclasses and validated at construction. Interpretation reads the table to know which verbs exist and what they mean; verification reads it to know the allowed-from and expected states; dispatch reads it to know the wire form and class. Nothing hard-codes a verb string, a wire form, or a state-transition rule outside the table. Adding a verb is a table edit, not a code change.

**The stdout contract is how the loop closes.** Every component prints one terse, machine-readable result line on stdout; Claude reads that line to decide what to do next. Diagnostics go to a logger on stderr. The result line is a stable, parseable contract surface — golden-tested the way generated output is. Communication stays over stdout until the future coordinator daemon exists; there is no side channel today.

The hard principle sitting above both: **Claude never emits G-code.** G-code comes only from the mill_ui compiler. No deterministic code path calls an LLM, and no interpretation step is asked to produce controller instructions directly.

## How to use

sentinel-live is driven with an AI copilot inside the project tree. The `.claude/commands/` directory carries the working personas:

| Command | Use it to |
|---------|-----------|
| `/architect` | Talk through a design decision or tradeoff before writing a spec |
| `/spec` | Draft a GitHub issue implementation spec |
| `/engineer` | Implement a feature or fix |
| `/debug` | Trace a failing run or a wrong verdict to its root cause |
| `/review` | Review code, the command table, or a spec against the project's discipline |
| `/invariants` | Extract and maintain the project's load-bearing rules |
| `/close-out` | Run verification, summarize, and commit |

A typical session is conversational — you describe what you want the machine to do, Claude interprets it into PML or a machine verb, the glue runs it against the simulator, and the verdict comes back:

```
you:    home the machine, then draw a 100mm line along X
claude: homed; ran 1 segment; end pos matches plan delta<0.001; no alarms; 0.4s sim time
```

Under the hood that is: interpret → author PML / select verb → mill_ui compile → `.nc` + plan → sentinel-send against grblsim → diff trace against plan → print the verdict.

## Structure

```
sentinel-live/
├── .claude/commands/   Working personas (architect, engineer, debug, review, spec, invariants, close-out)
├── conventions/        Python and markdown authoring discipline (the delta from the QPrime baseline)
├── docs/invariants/    Load-bearing rules — authored and maintained by /invariants
├── CLAUDE.md           Agent instructions: persona, capabilities, glossary, routing
└── README.md           This file
```

The runtime surfaces this project will grow — the command table, the jobs workspace layout, the deterministic glue scripts, and the trace-verdict module — land as the design issues that specify them are built. The load-bearing structural commitments are named above: the command table is the single source of truth for machine verbs, and stdout is the contract every component reports over.

## Scope boundaries

| In scope | Out of scope |
|----------|--------------|
| Interpreting speech into PML or a machine verb | Emitting G-code — that is mill_ui's compiler, never Claude |
| The machine-verb vocabulary and its command table | Reimplementing what mill_ui, sentinel-send, or grblsim already do |
| Deterministic glue orchestrating compile → dispatch → verify | Owning the compile, the stream, or the controller connection |
| A trace-vs-plan verdict as the correctness mechanism | LLM-judged "does this look right" verification |
| Terminal-first, non-visual verification | A live visual view (a future pure-observer on telemetry) |
| Dialog discipline for spoken/typed intent | A screen UI, projection on stock, or a session shop-state model (later) |
| stdout as the communication contract | A coordinator daemon owning the controller connection (later) |
| grblsim over TCP as the development target | Real-hardware control as the near-term target (the seam is designed for it) |

The out-of-scope column is not a roadmap of what is coming — it names what this project deliberately is not. Several of those things *are* coming (a visual observer, a session shop-state model, a coordinator daemon); this project's job is to wear in the vocabulary, dialog rules, and verification UX now, through real use, so those later layers inherit a proven interaction design.

## Requirements

- Python 3.11+, minimal dependencies (see `pyproject.toml` when the runtime lands)
- [mill_ui](https://github.com/qprime/mill_ui) — the PML compiler (external dependency)
- [SentinelSender](https://github.com/qprime/SentinelSender) — the G-code sender and machine-verb executor
- [grblsim](https://github.com/qprime/sim) — the GRBL protocol simulator, the development-time controller

## License

Copyright © 2026 Stephen S. Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.

## Vocabulary

- **PML** — Panel Markup Language, mill_ui's part-intent input format. Claude authors PML as a reviewable file; mill_ui compiles it to validated G-code plus a planned path and metrics.
- **Machine verb** — a closed-vocabulary command ("home", "jog X 10", "unlock") that Claude interprets into a single entry of the command table.
- **Command table** — the declarative YAML defining every machine verb: wire form, class, allowed-from states, expected resulting state. The single source of truth, read at interpretation, verification, and dispatch.
- **Verb class** — realtime / system / jog / stream; governs how and when a verb dispatches to the controller.
- **Plan** — mill_ui's compiled output alongside the G-code: the planned path and metrics a run is verified against.
- **Trace** — the simulator's recorded motion: segment endpoints, state transitions, alarms, sim time. Read after the fact for verification.
- **Verdict** — the one-line pass/fail result diffing trace against plan; the product of a run.
- **grblsim** — the GRBL 1.1 protocol simulator (Sentinel/sim) that plays the controller over TCP during development.
