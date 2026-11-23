# Sentinel Live roadmap

## The first demonstration

> Home the machine, then engrave a 250 mm compass rose on that panel.

One sentence, both kinds of input, run against grblsim. `home` resolves through
the command list and the controller moves within seconds. The compass rose
becomes PML, compiles through mill_ui, and runs once you have approved the
blueprint.

The [original compass rose recipe](https://github.com/qprime/mill_ui/blob/5689616557e2798b3b284be5660297face962d0c/docs/recipes/79_radial_compass_rose/example.pml.yml) specifies a 250 mm drawing. The original compile used one 1 mm tool at 0.3 mm depth and produced one `.nc` file.

Tooling is a pen, later a spring-loaded engraver with a single fixed depth. That
keeps the part to one tool, so the multi-`.nc` decision does not arise, and it
keeps the depth shallow, so the first run on hardware risks a scribbled panel
rather than a broken cutter.

**Components required:** project skeleton, [4] compile glue, the command list,
[6] send glue, [7] verify in its first form.

The [SentinelSender CLI](https://github.com/qprime/SentinelSender/blob/main/docs/contracts/commands.md) exposes homing, status, and job submission. Live still needs the wrappers and the approval and verification flow described in the [design](design.md). The simulation target needs homing and position reporting.

The run ends in one printed line naming what was homed, how much was sent
against how much was planned, and whether anything alarmed. Its exact format is
pinned when [7] is spec'd.

## The same pipeline against the machine

The identical pipeline, pointed at a real controller instead of grblsim. Both
target machines are already described on both sides of the boundary: mill_ui
carries `altmill_4x4.yml` and `genmitsu_4040_pro.yml`, and SentinelSender lists the AltMill on grblHAL and the Genmitsu 4040-Pro on GRBL 1.1. The [Sender support status](https://github.com/qprime/SentinelSender/blob/main/README.md#controllers-and-machines) describes the current hardware coverage.

## Capability tiers

Depth of instruction, not a sequence of work. The first demonstration already
exercises the first two tiers at their thinnest.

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

The pipeline is indifferent to what the PML describes: [4] writes a file and
shells out, [6] streams whatever comes back.
