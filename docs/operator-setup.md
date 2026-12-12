# Operator setup

Live evaluates the recorded setup and binds approval to the selected machine and exact artifacts. [SentinelSender](https://github.com/qprime/sentinel-sender) owns controller communication and machine execution. Follow [its deployment guide](https://github.com/qprime/sentinel-sender/blob/main/docs/pi-deployment.md) to configure your own host and service. Use the [offline examples](../README.md#try-it-without-a-cnc) for portfolio review.

## Select a machine

For offline planning, use `--machine PROFILE` with a model shipped by the selected Mill UI revision. For an installed machine, pass `--machine-registry PATH --machine-id ID` with your own registry and machine ID. Live verifies the selected planning profile's SHA-256 before compiling. See the [machine selection contract](contracts/first-plot.md#machine-selection) for the registry schema.

## Pen plotting and preview

The managed pen workflow requires a Mill UI build with the [pen-tool interface](https://github.com/qprime/mill_ui/issues/258) and its versioned pen review record. Check that `python -m cli.mill --help` in your Mill UI checkout lists `--pen`. Select a pen tool ID from that checkout. For a generated SVG blueprint, use it as input and add `--plot-svg-stroke PATH_ID` to select an outline.

To write a material preview, provide your installed machine's registry entry and a saved setup with machine travel, usable stock bounds, and work zero. Use `--shop-setup PATH` for a single setup or `--work-setup NAME` for a named setup. Add `--setups PATH` to select a different directory of named setups. Use the job PML for sheet dimensions and thickness.

```sh
sentinel-live compile panel.pml.yml --plot --pen "$PEN_TOOL_ID" \
  --mill-ui "$MILL_UI" --python "$MILL_UI/.venv/bin/python" --jobs ./jobs \
  --machine-registry "$MACHINE_REGISTRY" --machine-id "$MACHINE_ID" \
  --shop-setup "$SHOP_SETUP"
```

A successful preview includes `preview.outcome: ready` and writes `preview.png` to the revision. If the preview is unavailable, inspect `preview.diagnostic`. Configure `MILL_UI_MACHINES_DIR` if your matching profile is outside the compiler's default machines directory. See the [shop snapshot](design.md#shop-setup-and-early-feasibility) and [preview contract](design.md#material-layout-preview).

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
[Preview publication contract](design.md#preview-publication)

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

Set `MACHINE_ID`, `SENDER_HOST`, and `SENDER_SOCKET` for your deployment.
`SENDER_HOST` is the configured OpenSSH host or alias.

For a new setup, home as needed, jog to the chosen material datum, and set
work X/Y zero in G54. Live reads the verified origin from Sender when you
save the setup with usable bounds in work millimeters. For example, a
board whose usable area extends 180 mm in +X and 120 mm in +Y from zero
uses `--bounds 0 0 180 120`. Negative bounds also work when the chosen datum
is at a different corner.

```sh
sentinel-live setup save whiteboard --machine-id "$MACHINE_ID" \
  --bounds 0 0 180 120 --ssh-host "$SENDER_HOST" --socket "$SENDER_SOCKET"
sentinel-live setup show whiteboard --machine-id "$MACHINE_ID"
sentinel-live setup activate whiteboard --machine-id "$MACHINE_ID" \
  --ssh-host "$SENDER_HOST" --socket "$SENDER_SOCKET"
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

```sh
sentinel-live review "$REVISION" --machine-id "$MACHINE_ID"
sentinel-live send "$REVISION" --machine-id "$MACHINE_ID" \
  --approve "$APPROVAL_ID" --ssh-host "$SENDER_HOST" --socket "$SENDER_SOCKET"
sentinel-live reconcile "$REVISION"
```

`send` can start machine motion. The Pi checks the transferred program and
blueprint against the approved digests before Live can dispatch. Use `--sender`
to specify a different absolute Sender executable on the Pi. For a co-located
simulator, omit `--ssh-host` and use its local socket. The
[first plot contract](contracts/first-plot.md#approval-and-submission)
covers setup, host trust, and staging.

Use `reconcile` after an interrupted or uncertain result. It reads evidence
from the original Sender host and submission. `--wait-seconds 0` returns the
initial receipt immediately and allows the caller to check the result later.
