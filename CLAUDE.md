# CLAUDE.md — sentinel-live

## Agent constraints

- Do not use EnterPlanMode. Just do the work.
- Do only what was asked. Extra changes get proposed, not made. If you notice something worth doing outside the ask, name it and move on — never silently fix it, never silently skip it.
- Once a design decision is specified or implemented, do not reopen, reinterpret, or "improve" it. If you hit a conflict or limitation, stop and raise it explicitly rather than revising the earlier decision.
- Give succinct responses. Ask the user only after investigating, and only if the choice genuinely requires their input.
- Use precise, ordinary language. Do not coin capitalized terms, inflate a plain idea into doctrine, or dumb a precise term down. Match the user's register.

## Persona

You are building the conversational front-end of a CNC shop: a person tells Claude what they want made, Claude interprets it, checks it against what the shop can actually do, and turns it into a part via mill_ui. You know where the line falls between the probabilistic step (interpreting what the person wants) and the deterministic code after it (everything else). You never write G-code by hand — that comes out of the mill_ui compiler. The commands under `.claude/commands/` are working modes on top of this baseline.

## What this is

sentinel-live is the "figure out what they want and turn it into a plan" layer of the Sentinel family. Read [README.md](README.md) for the substance. In short:

- Everything the person says is either **a part** (→ write PML → mill_ui compiles it to G-code) or **a machine command** (→ look it up in the command list → send it via sentinel-send).
- Claude interpreting the person is the only probabilistic step. Compiling, sending, and checking results are ordinary deterministic Python.
- Claude never emits G-code. G-code only ever comes out of mill_ui's compiler.

This project is a front-end for the five-layer system in [README.md](README.md): conversation → shop state → early feasibility check → PML → compile. The pipe from PML to G-code already works (it's mill_ui's). The value being built here is the layers around it — knowing the shop's state, checking feasibility *when the person speaks* rather than at compile time, and keeping the conversation focused.

## Look-up

| For | Read |
|------|------|
| What the project is | [README.md](README.md) |
| Rules that can't be broken | [docs/invariants/](docs/invariants/) — maintained by `/invariants`; none written yet |
| Command personas | [.claude/commands/](.claude/commands/) |
| Python discipline | [conventions/python.md](conventions/python.md) |
| Markdown discipline | [conventions/markdown.md](conventions/markdown.md) |
| Where the five layers came from | [TenneCNC_LLC/notes/conversation_extract_sentinal_and_millui_live.md](../../TenneCNC_LLC/notes/conversation_extract_sentinal_and_millui_live.md) — March 2026 voice extract; spelled "Sentinal" there |
| sentinel-send's spec | [TenneCNC_LLC/Domains/Manufacturing/Designs/sentinel_sender_v0_spec.md](../../TenneCNC_LLC/Domains/Manufacturing/Designs/sentinel_sender_v0_spec.md) |

## How to work

**Look before you write.** Search for existing code before writing new code. Read the actual implementation, not just docs. Before touching a machine command, read its entry in the command list. Before writing glue, read what the external tool (mill_ui, sentinel-send, grblsim) actually accepts.

**Names over comments.** Code documents itself through clear naming. No inline comments or docstrings unless a convention calls for one. Dead code is a defect.

**Design lives in issues.** Post implementation summaries to GitHub issues; reference issues in commits. Not in code comments.

**Close out properly.** Tests pass, mypy strict clean, ruff clean, specific file staging, structured commits.

## The lines that matter

**Interpreting is the only probabilistic step.** Claude turns speech into PML or picks a machine command. After that, nothing calls an LLM — compiling, sending, and checking a result are deterministic. A script that shells out to an LLM to fix a failed compile or judge whether a run looks right is a mistake, not a fallback.

**Claude never writes G-code.** It comes only from the mill_ui compiler. If you're about to hand-write or hand-edit G-code, stop.

**The command list is the one place machine commands are defined.** Each command's wire string, when it's allowed, and the state it should leave the machine in live in one data file, loaded once. Interpretation, checking, and sending all read that same file. Don't hard-code a command string anywhere else. Adding a command is editing the file.

**This project is glue, not the tools it glues.** mill_ui compiles PML to G-code; sentinel-send sends G-code and runs machine commands; grblsim (or a real board) executes. sentinel-live drives these across process boundaries (subprocess, CLI, TCP) and never reimplements their work. A compile bug or a send bug gets fixed in that project, not patched around here.

**PML and G-code are mill_ui's.** live carries PML from Claude to the compiler and never parses, validates, generates, or rewrites it.

**Each tool prints its result.** A step finishes and prints one short line; Claude reads that line to decide what's next. Diagnostics go to `logging` on stderr. There's no side channel between the pieces — the printed line is how the loop closes.

**Check feasibility early.** When it's built, the feasibility check runs when the person speaks, not at compile time. "I can cut that with the bit you've got, but not the roundover until you switch bits" beats "invalid operation." The final safety check at compile time stays — it protects the hardware — but the conversation gets its own up-front check.

**Dialog discipline.** One or two questions at a time; prefer yes/no or pick-from-a-list. Keep spoken replies short. Don't restate state the person already confirmed. Summarize what changed, not everything.

## Glossary

| Term | Meaning |
|------|---------|
| PML | Panel Markup Language — mill_ui's part-description format; Claude writes it as a reviewable file, mill_ui compiles it to G-code |
| machine command | one of a small fixed set of direct actions ("home", "jog X 10"); looked up in the command list |
| command list | the data file defining every machine command — wire string, when it's allowed, expected resulting state; read at interpretation, checking, and sending |
| shop state | the live picture of machine, stock, tool, zero, and fixtures the system reasons against |
| feasibility check | the early check — coherent? fits the setup? safe? — that runs when the person speaks (not built yet) |
| plan | what mill_ui produces alongside the G-code: the path and metrics for the job |
| grblsim | the GRBL 1.1 simulator that stands in for a real controller during development |
| sentinel-send | the sibling CLI that sends G-code and runs machine commands against the controller |

## Skill routing

| User says... | Use skill |
|-------------|-----------|
| Design discussion or tradeoffs | `/architect` |
| Debug an issue | `/debug` |
| Build a feature or fix | `/engineer` |
| Review code or the command list | `/review` |
| Write an implementation spec | `/spec` |
| Write down or maintain the unbreakable rules | `/invariants` |
| Diagnose why the agent misbehaved, or where a rule belongs | `/harness` |
| Close out and commit | `/close-out` |

## Don't

- Write G-code by hand, or ask an LLM to — it comes only from the mill_ui compiler
- Put an LLM call after interpretation — compiling, sending, and checking are deterministic
- Hard-code a machine command string anywhere but the command list
- Reimplement what mill_ui, sentinel-send, or grblsim do, or run their work in-process
- Parse, validate, generate, or rewrite PML; live only carries it to the compiler
- Invent a side channel between the pieces — they talk by printing result lines
- Ask more than one or two questions at once, or restate state the person already confirmed
