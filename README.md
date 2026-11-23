# Sentinel Live

Sentinel Live is the planned conversational front end for the Sentinel CNC tools. An operator can describe a part, such as a panel with mounting holes, or request a machine action, such as homing. A conversational agent interprets the request. Deterministic Python coordinates the tools that compile, send, and verify it.

The Python package provides offline compilation, review records, and verification of saved operation replies. The [parent issue](https://github.com/qprime/sentinel-live/issues/1) tracks the first operator workflow.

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

## Offline use

Compile an existing PML file with an installed mill_ui checkout and its Python environment. The command prints one JSON result line with the new program and blueprint paths and sends compiler diagnostics to stderr.

```sh
sentinel-live compile part.pml.yml --mill-ui ~/Code/mill_ui \
  --python ~/Code/mill_ui/.venv/bin/python --jobs ./jobs
```

Add `--plot --machine genmitsu_4040_pro` for fixed-Z output on the Genmitsu. Use `--machine altmill_4x4` for the AltMill. Live requires an explicit mill_ui profile for plots and includes the selected `machine_profile` in its JSON result. `--plot-stroke-width 0.5` sets a 0.5 mm preview stroke.

For a shop machine, use its installed ID from a local copy of the [TenneCNC machine registry](https://github.com/qprime/tennecnc-machines). Add `--plot --machine-registry /path/to/machines.toml --machine-id genmitsu-4040` to the compile command. Live resolves the model and checks the mill_ui profile's SHA-256 before compiling. The result includes `machine_id` and `machine_profile_sha256` for review. See the [machine selection contract](docs/contracts/first-plot.md#machine-selection).

To plot one path from a generated mill_ui blueprint, use the SVG as the input and pass `--plot --machine <profile> --plot-svg-stroke <path-id>`. The preview shows the selected outline at its physical scale.

Use `sentinel-live verify --help` for saved Sender JSON replies and `sentinel-live check-command --help` for checks against a saved status reply. `check-part` accepts a [saved shop snapshot](docs/design.md#shop-setup-and-early-feasibility) and XY bounds in work coordinates. These commands operate on local files.

## Development

Start with [AGENTS.md](AGENTS.md) for repository instructions and links to the workflows for specifying, implementing, verifying, diagnosing, and reviewing a change. Use the [design](docs/design.md) to locate an integration boundary and the [invariants](docs/invariants/README.md) to check the guarantees it must preserve.

From a clean checkout with Python 3.11 or newer:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ".[dev]"
python -m ruff check .
python -m ruff format --check .
python -m mypy --strict src
python -m pytest
```

The same checks run in CI. The test suite uses fixtures at the external tool boundaries and runs without a controller or sibling tools.

## License

Copyright © 2026 Stephen S. Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.
