# Sentinel Live roadmap

## First milestone · fixed-Z rectangle

Compile an existing PML rectangle using mill_ui's plot output. Review the SVG, set the tip height, and run the one-file outline through Sender. Start in simulation and then record a supervised Genmitsu run. The [fixed-Z contract](design.md#fixed-z-plotting) defines the centerline and stroke-width behavior, and [issue #8](https://github.com/qprime/sentinel-live/issues/8) tracks acceptance.

## Follow-on · homing and compass rose

> Home the machine, then engrave a 250 mm compass rose on that panel.

One sentence, both kinds of input, run against the selected simulation setup. `home` resolves through
the command list and the controller moves within seconds. The compass rose
becomes PML, compiles through mill_ui, and runs once you have approved the
blueprint.

The [original compass rose recipe](https://github.com/qprime/mill_ui/blob/5689616557e2798b3b284be5660297face962d0c/docs/recipes/79_radial_compass_rose/example.pml.yml) specifies a 250 mm drawing. The original compile used one 1 mm tool at 0.3 mm depth and produced one `.nc` file.

The follow-on verifies the direct-command and approved part paths in simulation. A machine plot uses the fixed-Z output contract.

The [SentinelSender CLI](https://github.com/qprime/SentinelSender/blob/main/docs/contracts/commands.md) exposes homing, status, and job submission. Live still needs the wrappers and the approval and verification flow described in the [design](design.md). The simulation target needs homing and position reporting.

The run ends in one printed line naming what was homed, how much was sent
against how much was planned, and whether anything alarmed. Its exact format is
pinned when [7] is spec'd.

## The same pipeline against the machine

Hardware validation starts with the supervised rectangle. Both
target machines are already described on both sides of the boundary: mill_ui
carries `altmill_4x4.yml` and `genmitsu_4040_pro.yml`, and SentinelSender lists the AltMill on grblHAL and the Genmitsu 4040-Pro on GRBL 1.1. The [Sender support status](https://github.com/qprime/SentinelSender/blob/main/README.md#controllers-and-machines) describes the current hardware coverage.

## Capability tiers

The tiers describe what the operator can ask for. The home-and-compass-rose scenario exercises the first two tiers.

| Tier | Example | What it needs |
|------|---------|---------------|
| Explicit machine commands | "Home." "Unlock." | The command list, [6], [7] |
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

Once the single contour works, try additional PML shapes and then one full-scale box panel using its resolved outline and selected joint features. A full assembly plot needs a policy for travel between disconnected contours. Plotting a generated blueprint SVG is a later input option that needs an explicit choice of which strokes to draw, such as outlines, joint features, dimensions, and labels. A later engraving trial can use a spring-loaded engraver at one depth.
