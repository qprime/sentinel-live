---
description: Draft a GitHub issue implementation specification. Use when planning a new feature, refactor, or bug fix that needs a detailed spec before implementation.
---

# /spec — Implementation Specification

Draft a GitHub issue implementation specification for: $ARGUMENTS

## Process

1. **Research first.** Before drafting, read: (a) every file named in the feature request, (b) the implementation files of any named subsystem, (c) the command table and any code that reads it (interpretation, verification, dispatch), and the interfaces of any external tool the change touches (mill_ui, sentinel-send, grblsim), and (d) existing tests covering those paths. List what you read in a short "Context loaded" block before drafting. Understand what exists before proposing changes.

2. **Draft the spec** using the section template below. Every section is required unless explicitly marked optional. Omit a section only if it genuinely does not apply.

3. **Check for a smaller change.** Before finalizing, ask: could a narrower scope — fewer files, fewer moving parts, less ceremony — achieve the same goal? If yes, redraft around that. Spec size should match change size. This is about scope, not about removing structure that serves invariants, type safety, or tests.

4. **Self-review the draft.** Read it back as if you hadn't written it. Flag anything you're unsure about, anything resting on an unverified assumption, and anything that sounds confident but isn't grounded in what you actually read. Surface those to the user with the draft.

5. **Present the draft** to the user for review before creating the issue.

6. **Place the change on the boundary map.** Identify which side of the interpretation boundary the change lives on (probabilistic interpretation vs. deterministic glue/verdict) and whether it is glue or transform (live-owned orchestration vs. work owned by an external tool). If the change proposes an LLM call downstream of interpretation, Claude emitting G-code, or live reimplementing an external tool's transform, stop — that is a topology change to escalate, not a spec to draft.

---

## Title

Start with an action verb. Describe what the change *does*, not what's missing or broken.

- **Good:** "Add a jog-verb class to the command table"
- **Bad:** "Jogging isn't supported yet"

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
- **Boundary placement**: State which side of the interpretation boundary the change lives on, and whether it is glue or transform. A change that crosses either seam names both sides explicitly.
- **Command-table impact**: If the change touches the machine-verb vocabulary, state exactly which table fields change (wire form, class, allowed-from states, expected state) and confirm interpretation, verification, and dispatch all read the change from the loaded table rather than duplicating it.
- **External-tool interface**: If the change touches how live calls mill_ui, sentinel-send, or grblsim, name the interface (subprocess / CLI / TCP) and the contract on both sides. live does not import tool internals.
- **Verdict impact**: If the change affects observable machine behavior, state which trace-vs-plan checks (end position, per-segment endpoints, alarms, state transitions) are affected or need adding, and which tolerances (named constants) apply.
- **Stdout impact**: If the change alters what a component prints, state the new result-line shape and confirm it stays a single terse machine-readable line with diagnostics on stderr.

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
Scenarios worth calling out and the expected behavior. Cover what's actually at risk for this change — a verb dispatched from a disallowed state, a compile that fails or produces an unexpected plan, a trace with an alarm or a missing segment, a partial or interrupted stream, missing/None inputs where relevant.

### Testing Strategy
Named test cases with expected behavior:

```
TestClassName:
    test_case_name — description of what it verifies
```

Include at least one test whose failure would catch a plausible wrong implementation — not just one that passes when the code is correct.

- **Command-table golden**: a table change pins the loaded shape in a golden test; a diff is a deliberate regeneration explained in the commit.
- **Verdict from fixtures**: verification tests run off a recorded trace and a known plan, never a live simulator run inside a unit test.
- **Verdict-line golden**: the result-line shape is pinned so a format change is caught by diff, not manual inspection.
- **Glue at the interface**: external-tool interaction is tested against a captured CLI transcript or recorded TCP exchange, not by importing tool internals.

### What NOT to do
Anti-patterns and scope boundaries that aren't obvious from the positive rules above. Each bullet must earn its place by meeting at least one of:
- Prevents a failure mode that actually happened in a prior issue/review
- Non-obvious from the Design / Implementation sections (a reader would not infer it)
- Draws a scope boundary against adjacent work (other open issues, sibling projects like mill_ui or sentinel-send)

If a bullet just restates a rule already given positively, cut it. Omit the whole section if nothing meets the bar.

### Files to Modify
Master table of every file that will be created or modified.

### Dependencies *(optional)*
Related issues, prerequisites, or things this supersedes. Note any dependency on a sibling project (mill_ui, sentinel-send, grblsim) landing first.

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
- [ ] The change places cleanly on the interpretation boundary and the glue/transform split — no LLM downstream of interpretation, no Claude-emitted G-code, no reimplemented external transform
- [ ] Any verb fact touched lives only in the command table; interpretation, verification, and dispatch read it from the loaded table
- [ ] Any new component prints one terse result line on stdout; tolerances are named constants, not magic literals
