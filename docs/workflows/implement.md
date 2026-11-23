# Implement a change

1. Use the [design](../design.md) to find the affected stage and its owner. Read the [invariants](../invariants/README.md) and the linked contract for each sibling interface in scope.
2. For Python changes, follow the [Python convention](../../conventions/python.md). Verify how the current CLI accepts inputs, reports failures, and returns results before writing a wrapper.
3. Make the change through its normal entry point. Use existing tests and fixtures where they fit. Cover subprocess outcomes at the process boundary, including any rejection that still produces artifacts. Exercise changes to the command-list shape or result line with the applicable golden checks.
4. Update the owning docs for changed interfaces or behavior. Verify the change, then [review the diff](review.md).

## Verify a change

Run focused checks for the changed behavior, then the checks configured in the checkout. When configured, run `ruff check .`, `ruff format --check .`, `mypy --strict src`, and `python -m pytest`. For documentation changes, check links and examples and run `git diff --check`.

For integration work, use captured subprocess results or simulation to verify the compiler and sender handoffs. Read back the controller result before describing a job as complete. Record which checks ran and which require a configured sibling tool or supervised hardware. Actual machine motion requires operator authorization.
