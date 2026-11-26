# Repository Instructions

## Authority

- Follow the user's requirements and established architectural decisions. Raise conflicts or unsafe assumptions before changing an affected design.
- Before specifying, implementing, or reviewing a change, identify the operator step it affects and who owns the decision. Check Live's handoff against the [component responsibilities](docs/design.md#responsibilities). Raise any transfer of responsibility as a design decision.
- Start with the [README](README.md) for scope and current status. Read the relevant [design](docs/design.md) and [invariants](docs/invariants/README.md) before changing behavior.
- Read the [Python convention](conventions/python.md) before editing Python and use it when reviewing the diff. Use the [Markdown convention](conventions/markdown.md) when editing documentation.

## Implementation

- Make the smallest complete change. Read the actual entry points and check the current sibling interfaces before changing a handoff. The [design](docs/design.md) links to those interfaces.
- Update the owning design or invariant when a change alters a handoff, an operator-visible behavior, or a safety guarantee. Record lasting decisions there and link to them from the relevant issue.
- Use local checks and simulation for development. Actual machine motion requires explicit operator authorization.

## Development workflows

- [Design and specify a change](docs/workflows/specify.md)
- [Implement a change](docs/workflows/implement.md)
- [Build and verify](docs/workflows/implement.md#verify-a-change)
- [Diagnose a problem](docs/workflows/diagnose-and-measure.md)
- [Review and close out a change](docs/workflows/review.md)

## Repository workflow

- Work directly on `main` and push completed, verified changes there.
- Use a separate branch, worktree, or pull request when the project owner requests one.
