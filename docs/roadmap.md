# Sentinel Live roadmap

## First milestone · fixed-Z rectangle

Compile a PML rectangle with mill_ui's fixed-Z plot output. Approve the SVG, G54 contour entry, and retract height, then run the outline in Sender's managed marker mode. Verify the raised approach, drawing at work Z zero, and raised return to work XY zero in simulation and on the supervised Genmitsu. [Fixed-Z contract](design.md#fixed-z-plotting) · [Issue #8](https://github.com/qprime/sentinel-live/issues/8)

## Follow-on · homing and compass rose

> Home the machine, then engrave a 250 mm compass rose on that panel.

The agent selects `home` from the command list and Live verifies the result
through Sender. The 250 mm compass rose compiles through mill_ui and runs
after the operator approves its blueprint. [Issue #9](https://github.com/qprime/sentinel-live/issues/9)

The process test compiles the original MDF engraving recipe using mill_ui's
`altmill_4x4` planning profile and submits one program to a simulated GRBL
controller. The program uses Z motion and spindle commands in simulation.
The fixed-Z pen demonstration is the supervised rectangle in #8.
[Original compass rose recipe](https://github.com/qprime/mill_ui/blob/5689616557e2798b3b284be5660297face962d0c/docs/recipes/79_radial_compass_rose/example.pml.yml) · [Simulation test](contracts/first-plot.md#simulation-and-acceptance)

The home and send steps each emit a Live JSON result. The combined test
reports the home operation, the engraving run, the expected and completed
line counts, and the final controller state and alarm.

## The same pipeline against the machine

Hardware validation starts with the supervised rectangle. Both
target machines are already described on both sides of the boundary: mill_ui
carries `altmill_4x4.yml` and `genmitsu_4040_pro.yml`, and SentinelSender lists the AltMill on grblHAL and the Genmitsu 4040-Pro on GRBL 1.1. The [Sender support status](https://github.com/qprime/SentinelSender/blob/main/README.md#controllers-and-machines) describes the current hardware coverage.

## Capability tiers

The tiers describe what the operator can ask for. The home-and-compass-rose scenario exercises the first two tiers.

| Tier | Example | What it needs |
|------|---------|---------------|
| Explicit machine commands | "Home." | The command list, [6], [7] |
| Explicit part intent | "Engrave a 250 mm compass rose." | [4], and shop state for [2] |
| Contextual intent | "Make another one, 10 mm to the right." | Job history — what was made, where, with what |
| Grounded spatial intent | "Start here." "What's between these two points?" | Cameras, sensors, a mapping from observation to machine space |
| Cooperative machining | "Four shelves that fit inside this opening." | All of the above, together |

Shop state is required at explicit part intent — the feasibility check applies
to parts and is blocked on it. Contextual intent adds job history, which is a
record of what happened rather than a picture of current conditions.

## Capability arrives through mill_ui

live's reach grows when mill_ui gains a generator, with nothing in live
changing. Its recipe set already covers nesting, finger joints, dogbones,
tenons, heightfields, surface facing, engraved text, and multi-sheet
assemblies.

The fixed-Z workflow can compile additional PML shapes and one full-scale box panel. The generated blueprint input can select one closed outline by SVG path ID. Later work includes choosing which annotations to draw and how to travel between disconnected contours in a full assembly plot. An engraving trial can use a spring-loaded engraver at one depth.
