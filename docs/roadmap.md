# sentinel-live — roadmap

What the system demonstrates at each stage. Components and their build order
live in [design.md](design.md); this file names outcomes and references those
components by number. The reference runs one way — design.md never mentions a
milestone — so a component moving is one edit, here.

## The first demonstration

> Home the machine, then engrave a 250 mm compass rose on that panel.

One sentence, both kinds of input. `home` resolves through the command list and
the machine moves within seconds. The compass rose becomes PML, compiles through
mill_ui, and runs. Watching the two diverge is the architecture made visible.

The part is [79_radial_compass_rose](../../../mill_ui/docs/recipes/79_radial_compass_rose/example.pml.yml):
21 lines of PML, one tool at 1.00mm, 0.3mm deep, one `.nc` file. Rich parts cost
Claude no more than plain ones because mill_ui's generators do the work, and a
compass rose is something nobody believes a person hand-coded.

Tooling is a pen, later a spring-loaded engraver with a single fixed depth. That
keeps the part to one tool, so the multi-`.nc` decision in design.md does not
arise, and it keeps the depth shallow, so the first run on hardware risks a
scribbled panel rather than a broken cutter. A compliant tool also absorbs
Z-zero error, which is the setup mistake most likely to happen first.

**Components required:** project skeleton, ③ PML writer, ④ compile glue, the
command list, ⑥ send glue, ⑦ verify in its first form.

**Prerequisite owned elsewhere:** a machine-command execution path in
sentinel-send. It is the only one between the current state and a part running
end to end. Homing already works in grblsim, and status reports already carry
position, so nothing here waits on the simulator.

The run ends in one printed line naming what was homed, how much was sent
against how much was planned, and whether anything alarmed. Its exact format is
pinned when ⑦ is spec'd, against the fields that exist rather than against a
guess.

**Not in this milestone:** the ② feasibility check. It is blocked on shop state,
and it proves a different claim. This milestone shows the boundary holds.
Feasibility shows the conversation is good to use. Merging them is how a first
milestone turns into a year.

## The same pipeline against the machine

The identical pipeline, pointed at a real controller instead of grblsim. Both
target machines are already described on both sides of the boundary: mill_ui
carries `altmill_4x4.yml` and `genmitsu_4040_pro.yml`, and sentinel-send lists
the AltMill on grblHAL and the Genmitsu 4040-Pro on GRBL 1.1.

Because the tool is a pen, this is a low-stakes step rather than a leap, and it
can follow the simulated run closely.

## Capability tiers

Depth of instruction, not a sequence of work. The first demonstration already
exercises the first two tiers at their thinnest.

| Tier | Example | What it needs |
|------|---------|---------------|
| Explicit machine commands | "Home." "Unlock." | The command list, ⑥, ⑦ |
| Explicit part intent | "Engrave a 250 mm compass rose." | ③, ④, and shop state for ② |
| Contextual intent | "Make another one, 10 mm to the right." | Job history — what was made, where, with what |
| Grounded spatial intent | "Start here." "What's between these two points?" | Cameras, sensors, a mapping from observation to machine space |
| Cooperative machining | "Four shelves that fit inside this opening." | All of the above, together |

Shop state is required at explicit part intent, not later — the feasibility
check applies to parts and is blocked on it. Contextual intent adds job history,
which is a record of what happened rather than a picture of current conditions.
Keeping the two apart stops shop state from absorbing everything session-shaped.

## Capability arrives through mill_ui

live's reach grows when mill_ui gains a generator, with nothing in live
changing. Its recipe set already covers nesting, finger joints, dogbones,
tenons, heightfields, surface facing, engraved text, and multi-sheet
assemblies. Each is a sentence someone can say once the pipe runs.

The pipeline is indifferent to what the PML describes: ③ writes a file, ④ shells
out, ⑥ streams whatever comes back. Complexity lives in mill_ui, which is where
it has already been paid for.
