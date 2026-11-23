# Sentinel Live

Sentinel Live is the planned conversational front end for the Sentinel CNC tools. An operator can describe a part, such as a panel with mounting holes, or request a machine action, such as homing. A conversational agent interprets the request. Deterministic Python coordinates the tools that compile, send, and verify it.

The repository currently contains the design, roadmap, and development workflows. The [parent issue](https://github.com/qprime/sentinel-live/issues/1) tracks the first operator workflow, including the [Python scaffold](https://github.com/qprime/sentinel-live/issues/5) and [mill_ui compile wrapper](https://github.com/qprime/sentinel-live/issues/2).

## How it works

- **Part requests.** The agent produces a reviewable PML file. mill_ui compiles it to G-code and an SVG blueprint. The operator approves the blueprint before Live submits the job to SentinelSender. If the design needs revision, Live compiles it again for review.
- **Machine commands.** The agent selects an entry from the shared command list. That list defines the command, the states from which it is allowed, and the expected result. Live checks the current state before invoking SentinelSender and reports the verified outcome.

The five design layers are conversation, shop state, early feasibility, PML, and compilation. Shop state records the machine, stock, tool, work zero, and fixtures. The early check uses that setup to identify constraints while the operator is still describing the job. mill_ui performs its own validation during compilation. The [design](docs/design.md) shows how approval, sending, and verification fit after compilation.

The [roadmap](docs/roadmap.md) starts with a fixed-Z rectangle in simulation and on supervised hardware. The home-and-compass-rose demonstration follows. Projection, camera checks, and cut monitoring belong to the broader Sentinel system.

## Dependencies

The planned Live package targets Python 3.11 or newer. Its external tools are installed separately and invoked through their public interfaces.

- [mill_ui](https://github.com/qprime/mill_ui) compiles Panel Markup Language (PML) to G-code and produces SVG blueprints.
- [SentinelSender](https://github.com/qprime/SentinelSender) runs jobs and machine commands and reports controller state.
- [grblsim](https://github.com/qprime/sim) provides a GRBL simulator for development.

## Development

Start with [AGENTS.md](AGENTS.md) for repository instructions and links to the workflows for specifying, implementing, verifying, diagnosing, and reviewing a change. Use the [design](docs/design.md) to locate an integration boundary and the [invariants](docs/invariants/README.md) to check the guarantees it must preserve.

## License

Copyright © 2026 Stephen S. Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.
