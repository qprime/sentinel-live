---
layer: global
description: Draft a GitHub issue implementation specification. Use when planning a new feature, refactor, or bug fix that needs a detailed spec before implementation.
---

# /spec — Implementation Specification

Draft a GitHub issue implementation specification for: $ARGUMENTS

## Process

1. **Research first.** Before drafting, read: (a) every file named in the feature request, (b) the implementation files of any named subsystem, (c) the boundary contracts this change touches — the command table YAML (wire form, class, allowed-from states, resulting state) and the stdout-contract definitions, read identically at interpretation, verification, and dispatch — plus any invariant files under `docs/` governing the affected channel, and (d) existing tests covering those paths. List what you read in a short "Context loaded" block before drafting. Understand what exists before proposing changes.

2. **Draft the spec** using the section template below. Every section is required unless explicitly marked optional. Omit a section only if it genuinely does not apply.

3. **Check for a smaller change.** Before finalizing, ask: could a narrower scope — fewer files, fewer moving parts, less ceremony — achieve the same goal? If yes, redraft around that. Spec size should match change size. This is about scope, not about removing structure that serves invariants, type safety, or tests.

4. **Self-review the draft.** Read it back as if you hadn't written it. Flag anything you're unsure about, anything resting on an unverified assumption, and anything that sounds confident but isn't grounded in what you actually read. Surface those to the user with the draft.

5. **Present the draft** to the user for review before creating the issue.

6. **Identify the intent channel.** State up front whether the change touches the part-intent channel (PML → mill_ui compile → `sentinel-send`), the machine-verb channel (command table → `sentinel-send`), or the shared trace-verdict / stdout surface. The two channels have different contracts and different failure modes; a spec that blurs them is under-scoped.

7. **Trace the probabilistic/deterministic boundary.** Name where interpretation (Claude) ends and deterministic execution begins for this change. Confirm nothing downstream of that boundary becomes probabilistic and that Claude gains no path to emit G-code. If the change touches the command table, read it as the single source of truth consumed at interpretation, verification, and dispatch.

---

## Title

Start with an action verb. Describe what the change *does*, not what's missing or broken.

- **Good:** "Add drift detection for baseline version comparisons"
- **Bad:** "Projects don't know when their baseline is stale"

## Section Template

### Summary
1-3 sentences. What is being added, changed, or fixed. Actionable and specific.

### Motivation
Why this matters. Concrete pain points — user-facing or developer-facing. Not hypothetical benefits.

### Existing Architecture
What exists today that this change touches. Reference specific files and line numbers. Include function signatures, data flow, and relevant patterns. This section grounds the implementation in reality — do not skip it.

### Design
The technical approach:
- **Data flow**: How data moves through the system. Use an ASCII diagram only if the shape isn't obvious from prose.
- **Code signatures**: Exact dataclass fields, function signatures with type annotations
- **Invariant impact**: Which invariants does this touch? Note here if any are bent; full compliance statement goes in the Invariants section below.
- **Layer touched**: state whether the change is in parsing/AST, in the IR, or in codegen. Changes crossing multiple layers must name each layer's change separately.

- **Intent channel & boundary**: name which channel (part-intent PML vs machine verb) the change lives in and where the probabilistic/deterministic boundary sits for it. A design that lets Claude touch G-code, or a machine verb escape the command table, is a topology violation — flag it, don't spec it.
- **Layer note**: the compiler pattern's "layer touched" applies only to the layers this project owns — interpretation → glue → dispatch → trace-verdict. The PML → G-code IR/codegen lives in **mill_ui (external)**; changes there are out of scope and belong upstream.
- **Command table impact**: if a verb's wire form, class, allowed-from states, or resulting state changes, show the table diff — it is data read identically by all three consumers, so state the blast radius.
- **Cross-repo coupling**: call out any touch to the mill_ui PML contract, the SentinelSender CLI surface, or grblsim behavior explicitly.

### Constraint Interactions
How this feature interacts with existing features. For each relevant interaction:
- Is it compatible, mutually exclusive, or conditionally compatible?
- What validation enforces the constraint?

*Optional — omit only if the change is truly isolated (rare).*

### Implementation
Phased or numbered steps. For each step:
- Which file(s) change
- What specifically changes (field additions, new functions, modified logic)

Use a per-file change table when touching 3+ files:

| File | Change |
|------|--------|
| `path/to/file` | Description of change |

### Invariants
Which invariant files apply to this change. For each:
- Invariant ID and name
- Whether this change complies or requires a documented exception

### Edge Cases
Scenarios worth calling out and the expected behavior. Cover what's actually at risk for this change — missing/None inputs where relevant, adjacent work having or not having landed, analysis surfacing something unexpected, partial or conflicting state.

### Testing Strategy
Named test cases with expected behavior:

```
TestClassName:
    test_case_name — description of what it verifies
```

Include at least one test whose failure would catch a plausible wrong implementation — not just one that passes when the code is correct.

- **Purity check**: any generator change needs a test confirming same input produces same output across repeated calls.
- **IR snapshot**: changes that affect IR shape should include a test that pins the IR for a reference input.

- **Trace fixtures**: assert against recorded simulator motion traces and mill_ui plan artifacts, not live motion — the trace-verdict checks (end position within tolerance, per-segment endpoints, no alarms, clean state transitions) are the assertion surface.
- **Command table as data**: any table change needs tests that its wire forms parse and its allowed-from/resulting-state transitions validate.
- **stdout contract**: any change to a component's terse output needs a test pinning the exact verdict/result line — it is an interface Claude parses.
- The compiler pattern's IR-snapshot check does **not** apply here; the IR lives in mill_ui and is not this project's to pin.

### What NOT to do
Anti-patterns and scope boundaries that aren't obvious from the positive rules above. Each bullet must earn its place by meeting at least one of:
- Prevents a failure mode that actually happened in a prior issue/review
- Non-obvious from the Design / Implementation sections (a reader would not infer it)
- Draws a scope boundary against adjacent work (other open issues, sibling subsystems)

If a bullet just restates a rule already given positively, cut it. Omit the whole section if nothing meets the bar.

### Files to Modify
Master table of every file that will be created or modified.

### Dependencies *(optional)*
Related issues, prerequisites, or things this supersedes.

---

## Quality Checks

Before presenting the draft, verify:

- [ ] Every file referenced actually exists (or is explicitly marked as new)
- [ ] Line numbers are current (not stale)
- [ ] Function signatures match the actual codebase
- [ ] Invariant IDs are real
- [ ] No section is vague hand-waving
- [ ] Every "What NOT to do" bullet meets the bar; no bullet restates a positive rule from Design/Implementation
- [ ] Test cases have names, not just descriptions
- [ ] No path in the design lets Claude emit or hand-edit G-code, and no machine verb escapes the command table's closed vocabulary
- [ ] Nothing downstream of the interpretation boundary is probabilistic
- [ ] Any command-table change keeps wire form / class / allowed-from / resulting-state consistent across all three consumers
- [ ] stdout-contract output stays terse and machine-readable; changed lines are pinned by a test
- [ ] No sockets or push infrastructure introduced (stdout-read-by-Claude until the coordinator daemon exists)
