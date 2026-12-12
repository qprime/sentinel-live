# Sentinel Live

Sentinel Live is the planned conversational front end for the Sentinel CNC tools. An operator can describe a part, such as a panel with mounting holes, or request a machine action, such as homing. A conversational agent interprets the request. Deterministic Python coordinates the tools that compile, send, and verify it.

The Python package compiles parts, records review of the exact artifacts, and submits explicitly approved jobs to SentinelSender. The [parent issue](https://github.com/qprime/sentinel-live/issues/1) tracks the first operator workflow.

## How it works

- **Part requests.** The agent produces a reviewable PML file. mill_ui compiles it to G-code and an SVG blueprint. The operator approves the blueprint before Live submits the job to SentinelSender. If the design needs revision, Live compiles it again for review.
- **Machine commands.** The agent selects an entry from the shared command list. That list defines the command, the states from which it is allowed, and the expected result. Live checks the current state before invoking SentinelSender and reports the verified outcome.

The five design layers are conversation, shop state, early feasibility, PML, and compilation. Shop state records the machine, stock, tool, work zero, and fixtures. The early check uses that setup to identify constraints while the operator is still describing the job. mill_ui performs its own validation during compilation. The [design](docs/design.md) shows how approval, sending, and verification fit after compilation.

The [roadmap](docs/roadmap.md) starts with a pen-drawn rectangle in simulation and on supervised hardware. The home-and-compass-rose demonstration follows. Projection, camera checks, and cut monitoring belong to the broader Sentinel system.

## Dependencies

The planned Live package targets Python 3.11 or newer. Its external tools are installed separately and invoked through their public interfaces.

- [mill_ui](https://github.com/qprime/mill_ui) compiles Panel Markup Language (PML) to G-code and produces SVG blueprints.
- [SentinelSender](https://github.com/qprime/sentinel-sender) runs jobs and machine commands and reports controller state.
- [grblsim](https://github.com/qprime/sim) provides a GRBL simulator for development.

## Offline use

Compile an existing PML file with an installed mill_ui checkout and its Python environment. The command prints one JSON result line with the new program and blueprint paths and sends compiler diagnostics to stderr.

```sh
sentinel-live compile part.pml.yml --mill-ui ~/Code/mill_ui \
  --python ~/Code/mill_ui/.venv/bin/python --jobs ./jobs
```

Add `--plot --pen whiteboard-fine --machine genmitsu_4040_pro` for pen output on the Genmitsu. Use `--machine altmill_4x4` for the AltMill. Choose the installed pen by its Mill UI tool ID. The pen configuration supplies the mark width. Use `--plot-clearance MM` to override the sheet or machine clearance.

For a shop machine, use its installed ID from a local copy of the [TenneCNC machine registry](https://github.com/qprime/tennecnc-machines). Pass `--machine-registry /path/to/machines.toml --machine-id genmitsu-4040` in place of `--machine`. Live resolves the model and checks the mill_ui profile's SHA-256 before compiling. The result includes `machine_id` and `machine_profile_sha256` for review. See the [machine selection contract](docs/contracts/first-plot.md#machine-selection).

To plot one path from a generated mill_ui blueprint, use the SVG as input and add `--plot-svg-stroke <path-id>` to the pen compile. The preview shows the selected outline at its physical scale.

Use a Mill UI checkout with the [pen tool interface](https://github.com/qprime/mill_ui/issues/258). Live's `pen_review` result gives the pen, mark width, first-stroke G54 XY, and work clearance. Recompile and approve any legacy fixed-height plot before sending it.

Use `sentinel-live verify --help` for saved Sender JSON replies and `sentinel-live check-command --help` for checks against a saved status reply. `check-part` accepts a [saved shop snapshot](docs/design.md#shop-setup-and-early-feasibility) and XY bounds in work coordinates. These commands operate on local files.

## Preview the material layout

Compile for the installed machine and pass a material setup to save a
`preview.png` with that compile revision. The Genmitsu whiteboard uses the
named setup created in [Save and reuse a work setup](#save-and-reuse-a-work-setup).

```sh
sentinel-live compile part.pml.yml --plot --pen whiteboard-fine --mill-ui ~/Code/mill_ui \
  --python ~/Code/mill_ui/.venv/bin/python --jobs ./jobs \
  --machine-registry ~/Code/tennecnc-machines/machines.toml \
  --machine-id genmitsu-4040 --work-setup whiteboard
```

For a one-off material setup, use `--shop-setup PATH` with the selected
machine's XY bounds, the usable material bounds in work millimeters, and the
work origin in machine millimeters. Keep sheet dimensions and any required
thickness in the job's PML. Use `--setups PATH` to read a named setup from an
alternate location. [Shop snapshot fields](docs/design.md#shop-setup-and-early-feasibility)

The machine profile must match the digest recorded in the registry. Set
`MILL_UI_MACHINES_DIR` to a machines directory with the registry-pinned
profile if your mill_ui checkout has a different revision.
[Machine selection contract](docs/contracts/first-plot.md#machine-selection)

The compile result includes `preview.outcome` and `preview.png` when a preview
was requested. Each successful recompile draws the updated placement. If Live
reports `preview.outcome` as `unavailable`, see `preview.diagnostic` for the
missing input. [Preview contract](docs/design.md#material-layout-preview)

### Show previews on the shop display

On the Live workstation, start the preview server with the local IPv4 address
of the shop network interface. The default is `127.0.0.1` for local testing.
The port defaults to `8080`.

```sh
sentinel-live preview serve --bind "$SHOP_LAN_IP"
```

Start Sentinel Live View with `http://<live-workstation>:8080/preview.png`.
Add `--publish-preview` to the compile command above to update the display
with that revision. If a publishing compile cannot render a preview, the
display goes black. Clear it explicitly with `sentinel-live preview clear`.
The compile result reports `publication.outcome` separately from the local
render and compile outcomes.

Run serving, publishing, and clearing as the same user on the Live
workstation. They share `$XDG_STATE_HOME/sentinel-live/display/preview.sqlite3`
(`~/.local/state` if `XDG_STATE_HOME` is unset). Pass `--preview-state PATH`
to all three commands to use a different local database. The HTTP route
exposes the active PNG to clients that can reach the listening address.
[Preview publication contract](docs/design.md#preview-publication)

## Direct machine commands

For an explicit setup request against a local simulator, home the machine and
jog toward the board corner. The example distances are relative millimeters.
Choose each axis, direction, and distance from the current setup. Keep the
marker clear of the board during XY travel and lower it in small Z increments
until the tip touches.

```sh
sentinel-live command home --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
sentinel-live command jog --axis x --distance-mm 10 \
  --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
sentinel-live command jog --axis y --distance-mm 12 \
  --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
sentinel-live command jog --axis z --distance-mm -0.5 \
  --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
```

At the chosen origin, use `--axis all` to set X, Y, and Z together. Use
`--axis z` when the XY origin is already set. That leaves the X/Y offsets in
place. Use `--axis x` or `--axis y` to set those axes individually.

```sh
sentinel-live command zero --axis all --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
sentinel-live command zero --axis z --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
```

Once Sender confirms work Z zero, jog up by a distance that clears the board
and fixtures within the machine's travel.

```sh
sentinel-live command jog --axis z --distance-mm 4 \
  --machine-id "$SIM_MACHINE_ID" --socket "$SIM_SENDER_SOCKET"
```

Live checks fresh status for the selected machine. A completed jog reports
the requested axis and distance and Sender's final `machine_position_mm`.
A completed zero reports the selected axes and the confirmed
`work_position_mm` in the active work coordinate system. Wait for
`completed` before continuing setup. Jog waits on one Sender connection.
Home and zero can return `pending` with `--wait-seconds 0`.

For an explicit request on another Sender host, provide the host and its private
socket with `--ssh-host` and `--socket`. The command can start motion on the
selected machine.

## Save and reuse a work setup

For a new setup, home as needed, jog to the chosen material datum, and set
work X/Y zero in G54. Live reads the verified origin from Sender when you
save the setup with usable bounds in work millimeters. For example, a
board whose usable area extends 180 mm in +X and 120 mm in +Y from zero
uses `--bounds 0 0 180 120`. Negative bounds also work when the chosen datum
is at a different corner.

```sh
sentinel-live setup save whiteboard --machine-id genmitsu-4040 \
  --bounds 0 0 180 120 --ssh-host cncpi --socket /run/sentinel-sender/control.sock
sentinel-live setup show whiteboard --machine-id genmitsu-4040
sentinel-live setup activate whiteboard --machine-id genmitsu-4040 \
  --ssh-host cncpi --socket /run/sentinel-sender/control.sock
```

Each machine has its own named records under
`$XDG_STATE_HOME/sentinel-live/setups` (default `~/.local/state` for
`XDG_STATE_HOME`). Use `--setups PATH` to select another location. Repeating
`save` updates that named record.

To reuse a setup, confirm the material is still at its saved position and
use `activate`. A matching G54 XY verifies the existing zero without a
write or a jog, including after homing. Reuse the established zero for
subsequent jobs while the setup and Sender's work reference stay valid.

If XY differs, Live reports the observed and expected values. When the
material is still at its marked position, an explicit `--restore` writes
the saved XY with the axes stationary and preserves the stored Z offset.
When the material datum moved, set XY at the new datum and save that
setup. Touch off Z for a new tool or surface, after an XY change, or when
Sender needs a fresh Z reference. Use `zero --axis z` to keep the
established XY zero.

Use `--shop-setup PATH` on `activate` to update a matching shop snapshot for
`check-part`. Record each fixture keep-out with `--fixture X_MIN Y_MIN X_MAX Y_MAX`,
or confirm there are none with `--no-fixtures` when saving. Without either,
fixture locations remain unknown and feasibility asks for confirmation.

## Review and submit one part

Pass the `revision` from a successful `compile` to `review`. Open the SVG at
the reported `blueprint` path and confirm the target machine and mode. For a pen
plot, confirm the installed pen, touched-off G54, and physical clearance
against `pen_review`. Live takes the managed entry and clearance from that
record. Sender approaches the first stroke from the current position and
returns raised to work X0 Y0. Supply the `approval_id` only after the
operator approves that exact revision.

Run Live on Skytech or another Linux workstation. For the Genmitsu lab setup,
use the `cncpi` OpenSSH alias and the Pi's private Sender socket.

```sh
sentinel-live review "$REVISION" --machine-id genmitsu-4040
sentinel-live send "$REVISION" --machine-id genmitsu-4040 \
  --approve "$APPROVAL_ID" --ssh-host cncpi --socket /run/sentinel-sender/control.sock
sentinel-live reconcile "$REVISION"
```

`send` can start machine motion. The Pi checks the transferred program and
blueprint against the approved digests before Live can dispatch. Use `--sender`
to specify a different absolute Sender executable on the Pi. For a co-located
simulator, omit `--ssh-host` and use its local socket. The
[first plot contract](docs/contracts/first-plot.md#approval-and-submission)
covers setup, host trust, and staging.

Use `reconcile` after an interrupted or uncertain result. It reads evidence
from the original Sender host and submission. `--wait-seconds 0` returns the
initial receipt immediately and allows the caller to check the result later.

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

The same checks run in CI. The test suite uses fixtures at the external tool boundaries and runs without a
controller or sibling tools. To exercise the real compiler, Sender CLI, and
Sender service on an isolated GRBL pseudo-terminal, run the
[first plot integration test](docs/contracts/first-plot.md#simulation-and-acceptance).

## License

Copyright © 2026 Stephen S. Quinlan. All rights reserved.

This repository is published for portfolio and review purposes. No license is granted to use, copy, modify, or distribute this code or its contents. If you're interested in using any part of this work, please get in touch.
