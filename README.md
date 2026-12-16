# Sentinel Live

[Compare two layouts and follow the approval checks](https://qprime.github.io/sentinel-live/) · [Engineering decisions and techniques](https://qprime.github.io/sentinel-live/#engineering)

Sentinel Live is a Python coordinator for CNC jobs and machine commands. A conversational agent can supply a Panel Markup Language (PML) design or select a command from a catalog. Live invokes the compiler, binds operator approval to the exact artifacts and target, then checks SentinelSender's result.

## Try it without a CNC

From the repository root, install Live with Python 3.11 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ".[dev]"
sentinel-live check-part examples/setup.json --mode mill \
  --tool-id demo-endmill --bounds 25 20 85 60
python -m pytest
```

The sample returns `"outcome": "ready"`. It checks the proposed panel against fictional stock, fixture, work-zero, and machine bounds. Change the bounds to `105 2 115 12` to see the fixture rejection. The default test suite uses local fixtures and requires neither sibling checkout nor a controller.

## Compile a sample panel

This optional walkthrough uses the public [mill_ui](https://github.com/qprime/mill_ui) compiler. It produces G-code and an SVG for inspection.

1. In a separate mill_ui checkout, check out [`e5cb275`](https://github.com/qprime/mill_ui/commit/e5cb2751f8a0030c89bb8520a756f2f0d4e924b7). Follow its [build instructions](https://github.com/qprime/mill_ui/blob/e5cb2751f8a0030c89bb8520a756f2f0d4e924b7/README.md#quick-start) using Python 3.12 or newer and build its native CAM extension. If Apple Clang cannot find standard C++ headers, apply the [macOS SDK workaround](https://github.com/qprime/sentinel-sender/blob/main/docs/cpp-build.md#macos-sdk-headers) to the Mill UI CMake configure command.
2. Back in this repository, set `MILL_UI` to the absolute path of that checkout. Clear any `MILL_UI_MACHINES_DIR` override to use its shipped machine profile.

```sh
sentinel-live compile examples/panel.pml.yml --mill-ui "$MILL_UI" \
  --python "$MILL_UI/.venv/bin/python" --jobs ./jobs \
  --machine-registry examples/machines.toml --machine-id demo-router
```

The command reports the paths of the generated programs and blueprints in one JSON line. Open the SVG at a path in `blueprints`. Pass the reported `revision` directory to `sentinel-live review REVISION --machine-id demo-router` to inspect the approval record. The included registry is for offline review and uses a synthetic machine ID.

The public compiler revision supports this milling example. The [managed pen workflow](docs/operator-setup.md#pen-plotting-and-preview) requires a Mill UI build with its newer pen-tool interface. Live renders a local PNG for compatible plot revisions. Live can also [publish the active preview](docs/operator-setup.md#show-previews-on-the-shop-display) to [Sentinel Live View](https://github.com/qprime/sentinel-live-view) over HTTP.

## Read the code

- [Compile and classify artifacts](src/sentinel_live/compile.py)
- [Bind review to the exact artifacts and target](src/sentinel_live/approval.py)
- [Submit and reconcile jobs through SentinelSender](src/sentinel_live/submit.py)
- [Check terminal controller evidence](src/sentinel_live/verify.py)

The [design](docs/design.md) maps component responsibilities. The [operator setup guide](docs/operator-setup.md) documents configured deployments. The [integration tests](docs/contracts/first-plot.md#simulation-and-acceptance) use locally built [SentinelSender](https://github.com/qprime/sentinel-sender) and a simulated controller.

## Development

Use the environment from [Try it without a CNC](#try-it-without-a-cnc). CI runs the same checks.

```sh
python -m ruff check .
python -m ruff format --check .
python -m mypy --strict src
python -m pytest
```

See [AGENTS.md](AGENTS.md) for repository conventions and the [invariants](docs/invariants/README.md) for the guarantees the code preserves.

## Copyright

All rights reserved. This repository is shared for portfolio review. See [COPYRIGHT](COPYRIGHT).
