# sentinel-live

**Talk to Claude; it turns what you want into a machined part.**

sentinel-live is the conversational front-end of the Sentinel CNC family. You say what you want made — "cut a 100mm square with four mounting holes" — and Claude works out what you mean, checks it against what the shop can actually do right now, writes it up as PML, and hands that to mill_ui to compile into G-code. You can also just tell the machine to do something directly — "home," "jog X 10" — and it does that.

The idea is to change CNC from *program the machine* to *instruct the shop assistant*. Interpreting what you mean is the only probabilistic step; everything after it is ordinary deterministic Python calling tools that already exist.

## The two kinds of input

Everything you say is one of two things:

1. **A part.** "Make a 200x150 panel with a pocket in the middle." Claude turns this into PML — mill_ui's part-description format — as a file you can look at before it runs. mill_ui compiles that PML into G-code and a blueprint drawing. You open the drawing and approve the shape; nothing reaches the machine until you do. If it's wrong, Claude rewrites the PML and it compiles again. This is the main job.

2. **A machine command.** "Home the machine." "Unlock." "Jog X ten millimeters." These are a small, fixed list of things the machine can do directly. Each one is defined in a data file (see [the command list](#the-command-list)) — what to send, when it's allowed, what state the machine should end up in. Claude picks the right one and sends it via sentinel-send.

Claude interprets; everything after interpretation is deterministic. Claude never writes G-code itself — that only ever comes out of the mill_ui compiler.

## Where the real work is

The hard part of this project isn't the pipe from PML to G-code — mill_ui already does that. The hard part is everything that makes the conversation trustworthy, and it's the layers around the pipe:

**Knowing the shop's state.** What machine, what stock is on it, what tool is loaded, where zero is, what fixtures are in the way. Once the system holds this, it stops asking dumb questions — it already knows the bit is a quarter-inch endmill, so it knows what you can and can't cut right now.

**Checking feasibility early — when you say it, not when it compiles.** This is the piece that isn't built yet, and it's the one that matters most. Early checking feels like collaboration: *"I can cut that pocket with the bit you've got, but you'll need to switch bits for the roundover."* Late checking feels like a compiler error: *"invalid operation."* Same information, completely different experience. The final safety check at compile time stays — that protects the hardware — but the conversation needs its own check that happens up front.

**Talking like a person, not an LLM.** Ask one or two questions at a time, prefer yes/no or pick-from-a-list, keep spoken replies short, put detail on a screen, and never re-read back state you've already confirmed. Left alone, an LLM says a thousand words where a focused back-and-forth would do. The rules that prevent that live in the command personas under [.claude/commands/](.claude/commands/).

## The five layers

This is the shape of the full system. Not all of it exists yet.

1. **Conversation** — speech or text into structured intent: what part, how many, where, what finish, what tolerances.
2. **Shop state** — a live picture of the machine, stock, tool, zero, and fixtures. *(Needs building.)*
3. **Early feasibility check** — is the request coherent, does it fit the current setup, is it safe? Returns one of: fine / fine-with-assumptions / needs-a-question / can't-do-it. *(Needs building — the missing piece.)*
4. **PML** — once the request is grounded, write it as PML. A verified description, not a guess.
5. **Compile + hard safety check** — mill_ui turns PML into G-code and does the final hardware-protecting checks. *(Exists.)*

Later layers of the broader Sentinel system — projecting the plan onto the stock with a laser, a camera checking stock and clamp placement, monitoring the cut for trouble — build on this front-end but aren't part of sentinel-live's job.

## What exists and what doesn't

**Already works (in mill_ui):**

- PML — the part-description format
- NL → PML today, via Claude Code
- PML → G-code compiler, with its safety checks
- Geometry generators — grids of holes and pockets, concentric patterns
- SVG export from the geometry

**Still to build (here):**

- The early feasibility check between conversation and PML
- The shop-state model — first-class, persists across the session
- The command list for machine commands, and the glue that sends them
- The dialog discipline that keeps the conversation focused

## Where this is going

The first thing to prove is the whole path end to end: someone says "home the machine, then engrave a 250mm compass rose on that panel," and the machine does it, with a pen in the collet and a printed line at the end saying what actually ran. Everything past that — remembering what you made last, pointing at the stock and saying "start here," asking for four shelves that fit an opening — builds on the same boundary. [docs/roadmap.md](docs/roadmap.md) lays out that path and what each step needs.

## How you use it

You drive sentinel-live by talking to Claude inside the project. The personas under [.claude/commands/](.claude/commands/) are working modes:

| Command | Use it to |
|---------|-----------|
| `/architect` | Talk through a design decision before writing it up |
| `/spec` | Draft a GitHub issue spec |
| `/engineer` | Build a feature or fix |
| `/debug` | Track down why something went wrong |
| `/review` | Review code, the command list, or a spec |
| `/invariants` | Write down and maintain the rules that can't be broken |
| `/close-out` | Verify, summarize, and commit |

## Two things to hold steady

**The command list is a data file, not code.** Every machine command lives in one place — what it sends, when it's allowed, what state it should leave the machine in. Adding a command is editing that file, not writing new sending code. Nothing hard-codes a command string somewhere else.

**Each tool prints its result.** When a step finishes, it prints a short line saying what happened, and Claude reads that line to decide what's next — the same way a person reads the terminal. That's how the loop closes today; there's no other channel between the pieces.

## Requirements

Python 3.11+ and minimal dependencies of its own. sentinel-live is glue, so the tools it drives have to be present and runnable — it doesn't discover them, vendor them, or degrade without them.

- [mill_ui](https://github.com/qprime/mill_ui) — the PML compiler
- [SentinelSender](https://github.com/qprime/SentinelSender) — sends G-code and runs machine commands
- [grblsim](https://github.com/qprime/sim) — the GRBL simulator used during development

## License

Copyright © 2026 Stephen S. Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.

## Vocabulary

- **PML** — Panel Markup Language, mill_ui's part-description format. Claude writes it as a file you can review; mill_ui compiles it to G-code.
- **Machine command** — one of a small fixed set of direct actions ("home", "jog X 10", "unlock"), each defined in the command list.
- **Command list** — the data file defining every machine command: what it sends, when it's allowed, what state it should leave the machine in.
- **Shop state** — the live picture of machine, stock, tool, zero, and fixtures the system reasons against.
- **Plan** — what mill_ui produces alongside the G-code: the path and metrics for the job.
- **grblsim** — the GRBL 1.1 simulator that stands in for a real controller during development.
