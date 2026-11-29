from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath

from sentinel_live.approval import MarkerRun, confirm_review, prepare_review
from sentinel_live.commands import CommandArguments, load_commands
from sentinel_live.compile import (
    CompileConfig,
    CompileOutcome,
    CompileResult,
    PlotOptions,
    compile_pml,
)
from sentinel_live.dispatch import DispatchResult, dispatch_command
from sentinel_live.feasibility import FeasibilityOutcome, PartRequest, check_part
from sentinel_live.machine_registry import MachineSelection, PlanningProfile, load_preview_travel
from sentinel_live.modes import PartMode
from sentinel_live.preview import PROFILE_TRAVEL_LABEL, TRAVEL_LABEL, PreviewSetup, render_preview
from sentinel_live.preview_publication import PreviewStore, preview_server
from sentinel_live.revision import load_compile, record_compile
from sentinel_live.shop import Bounds, Machine, read_setup, write_setup
from sentinel_live.ssh_sender import SshSender
from sentinel_live.submit import SenderEndpoint, Submission, reconcile_part, send_part
from sentinel_live.verify import (
    OperationIdentity,
    Verification,
    VerificationOutcome,
    command_allowed,
    verify_command,
    verify_part,
)
from sentinel_live.work_setup import WorkSetup, WorkSetupKey, work_setup_root

logger = logging.getLogger(__name__)
_DEFAULT_REMOTE_SENDER = Path("/opt/sentinel-sender/current/bin/sentinel-sender")
_WORK_SETUP_WAIT_SECONDS = 30


def _compile(args: argparse.Namespace) -> int:
    if not args.plot and any(
        value is not None for value in (args.pen, args.plot_clearance, args.plot_svg_stroke)
    ):
        raise ValueError("--pen, --plot-clearance, and --plot-svg-stroke require --plot")
    if args.plot and args.pen is None:
        raise ValueError("Select an installed pen with --pen ID")
    if (args.machine_registry is None) != (args.machine_id is None):
        raise ValueError("--machine-registry and --machine-id are required together")
    preview_requested = args.shop_setup is not None or args.work_setup is not None
    if args.publish_preview and (not preview_requested or args.machine_registry is None):
        raise ValueError("--publish-preview requires a registered machine and a preview setup")
    plot = PlotOptions(args.pen, args.plot_clearance, args.plot_svg_stroke) if args.plot else None
    selection = (
        MachineSelection(args.machine_registry, args.machine_id)
        if args.machine_registry is not None
        else None
    )
    config = CompileConfig(args.mill_ui, args.python, args.jobs, args.machine, selection)
    store = PreviewStore(args.preview_state) if args.publish_preview else None
    generation = store.begin() if store is not None else None
    result = compile_pml(args.input, config, plot=plot)
    try:
        record_compile(result)
    except OSError as error:
        result = replace(
            result,
            outcome=CompileOutcome.ERROR,
            programs=(),
            blueprints=(),
            pen_review=None,
            diagnostic=f"Could not record the compile revision: {error}",
        )
    if result.stderr.strip():
        logger.warning("%s", result.stderr.rstrip())
    if result.diagnostic:
        logger.warning("%s", result.diagnostic)
    preview_fields = {}
    if preview_requested:
        preview = _compile_preview(args, result, selection)
        preview_fields["preview"] = preview
        if store is not None and generation is not None:
            preview_fields["publication"] = _publish_compile_preview(
                store, generation, preview["png"]
            )
    print(
        json.dumps(
            {
                "step": "compile",
                "outcome": result.outcome,
                "mode": result.mode,
                "machine_id": result.machine_id,
                "machine_profile": result.machine_profile,
                "machine_profile_sha256": result.machine_profile_sha256,
                "revision": str(result.output_dir.parent) if result.output_dir else None,
                "output_dir": str(result.output_dir) if result.output_dir is not None else None,
                "programs": [str(path) for path in result.programs],
                "blueprints": [str(path) for path in result.blueprints],
                "returncode": result.returncode,
                **({"pen_review": result.pen_review.fields()} if result.pen_review else {}),
                **preview_fields,
            },
            separators=(",", ":"),
        )
    )
    if result.outcome is CompileOutcome.DESIGN_REJECTED:
        return 3
    return int(result.outcome is not CompileOutcome.READY)


def _compile_preview(
    args: argparse.Namespace, result: CompileResult, selection: MachineSelection | None
) -> dict[str, str | None]:
    try:
        if result.outcome is not CompileOutcome.READY or result.output_dir is None:
            raise ValueError(
                result.diagnostic or "A successful compile is required for the preview"
            )
        if result.pen_review is None:
            raise ValueError("Top-down work-coordinate geometry is currently available for plots")
        if selection is None:
            raise ValueError("Preview requires --machine-registry and --machine-id")
        setup = _preview_setup(args, result, selection)
        png = result.output_dir.parent / "preview.png"
        render_preview(result.pen_review, png, setup)
    except (ValueError, OSError, ArithmeticError, RecursionError) as error:
        diagnostic = str(error)
        logger.warning("Preview unavailable: %s", diagnostic)
        return {"outcome": "unavailable", "png": None, "diagnostic": diagnostic}
    return {"outcome": "ready", "png": str(png), "diagnostic": None}


def _publish_compile_preview(
    store: PreviewStore, generation: int, png_path: str | None
) -> dict[str, str | None]:
    try:
        png = Path(png_path).read_bytes() if png_path is not None else None
        current = store.finish(generation, png)
    except (OSError, sqlite3.Error) as error:
        logger.warning("Could not update the active preview: %s", error)
        return {"outcome": "error", "diagnostic": str(error)}
    if not current:
        return {"outcome": "superseded", "diagnostic": None}
    return {"outcome": "published" if png is not None else "cleared", "diagnostic": None}


def _serve_preview(args: argparse.Namespace) -> int:
    store = PreviewStore(args.preview_state)
    with preview_server((args.bind, args.port), store) as server:
        print(
            json.dumps(
                {
                    "step": "preview-serve",
                    "outcome": "listening",
                    "host": args.bind,
                    "port": server.server_port,
                },
                separators=(",", ":"),
            ),
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


def _clear_preview(args: argparse.Namespace) -> int:
    PreviewStore(args.preview_state).clear()
    print(json.dumps({"step": "preview-clear", "outcome": "cleared"}, separators=(",", ":")))
    return 0


def _preview_setup(
    args: argparse.Namespace, result: CompileResult, selection: MachineSelection
) -> PreviewSetup:
    if args.shop_setup is not None:
        return PreviewSetup.from_shop(read_setup(args.shop_setup), selection.machine_id)
    key = WorkSetupKey(args.setups, selection.machine_id, args.work_setup)
    try:
        saved = key.load()
    except FileNotFoundError as error:
        raise ValueError(
            f"Save work setup {key.name!r} for {key.machine_id!r} or select an existing setup"
        ) from error
    assert result.machine_profile is not None and result.machine_profile_sha256 is not None
    travel = load_preview_travel(
        selection, PlanningProfile(result.machine_profile, result.machine_profile_sha256)
    )
    label = PROFILE_TRAVEL_LABEL if travel.from_profile else TRAVEL_LABEL
    return PreviewSetup(
        Machine(selection.machine_id, travel.bounds), saved.stock, saved.origin, label
    )


def _marker_run(args: argparse.Namespace) -> MarkerRun | None:
    entry_x, entry_y, retract_z = args.entry_x, args.entry_y, args.retract_z
    if args.managed is None:
        if any(value is not None for value in (entry_x, entry_y, retract_z)):
            raise ValueError("Entry and retract require --managed marker")
        return None
    if entry_x is None or entry_y is None or retract_z is None:
        raise ValueError("Managed marker requires --entry-x, --entry-y, and --retract-z")
    return MarkerRun(entry_x, entry_y, retract_z)


def _review(args: argparse.Namespace) -> int:
    try:
        review = prepare_review(load_compile(args.revision), args.machine_id)
    except (OSError, ValueError, RecursionError) as error:
        logger.warning("%s", error)
        print(json.dumps({"step": "review", "outcome": "rejected"}, separators=(",", ":")))
        return 1
    print(
        json.dumps(
            {
                "step": "review",
                "outcome": "ready",
                **review.fields(),
                "approval_id": review.approval_id,
            },
            separators=(",", ":"),
        )
    )
    return 0


def _sender_executable(path: Path | None) -> Path:
    return path.expanduser().absolute() if path is not None else Path("sentinel-sender")


def _sender_endpoint(
    args: argparse.Namespace, *, remote_jobs: PurePosixPath | None = None
) -> SenderEndpoint:
    if args.ssh_host is None:
        if remote_jobs is not None:
            raise ValueError("--remote-jobs requires --ssh-host")
        return SenderEndpoint(_sender_executable(args.sender), args.socket.expanduser().absolute())
    sender = args.sender or _DEFAULT_REMOTE_SENDER
    if not args.socket.is_absolute() or not sender.is_absolute():
        raise ValueError("The SSH Sender executable and socket paths must be absolute")
    return SenderEndpoint(sender, args.socket, SshSender(args.ssh_host, remote_jobs))


def _submission_result(step: str, revision: Path, report: Submission) -> int:
    if report.diagnostic:
        logger.warning("%s", report.diagnostic)
    print(
        json.dumps(
            {"step": step, "revision": str(revision), **report.fields()}, separators=(",", ":")
        )
    )
    if report.outcome is VerificationOutcome.PENDING:
        return 4
    return int(report.outcome is not VerificationOutcome.COMPLETED)


def _send(args: argparse.Namespace) -> int:
    revision = args.revision.resolve()
    try:
        if args.approve is None:
            raise ValueError("Explicit approval of the reviewed revision is required")
        result = load_compile(revision)
        review = prepare_review(result, args.machine_id)
        approval = confirm_review(review, approved=args.approve == review.approval_id)
        endpoint = _sender_endpoint(args, remote_jobs=args.remote_jobs)
        report = send_part(result, approval, endpoint, wait_seconds=args.wait_seconds)
    except (OSError, ValueError, RecursionError) as error:
        report = Submission(VerificationOutcome.REJECTED, str(error))
    return _submission_result("send", revision, report)


def _reconcile(args: argparse.Namespace) -> int:
    revision = args.revision.resolve()
    report = reconcile_part(revision, _sender_executable(args.sender) if args.sender else None)
    return _submission_result("reconcile", revision, report)


def _verify(args: argparse.Namespace) -> int:
    identity = OperationIdentity(args.service_id, args.operation_id, args.run_id)
    try:
        marker_run = _marker_run(args)
        if args.command is not None and marker_run is not None:
            raise ValueError("Managed marker verification requires a run ID")
        raw = args.reply.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        result = Verification(identity, diagnostic=str(error))
    else:
        if args.command is not None:
            command = load_commands().find(args.command)
            if command is None:
                raise ValueError(f"Unknown command: {args.command}")
            result = verify_command(raw, identity, command)
        else:
            result = verify_part(raw, identity, marker_run)
    if result.diagnostic:
        logger.warning("%s", result.diagnostic)
    print(result.result_line())
    if result.outcome is VerificationOutcome.PENDING:
        return 4
    return int(result.outcome is not VerificationOutcome.COMPLETED)


def _check(args: argparse.Namespace) -> int:
    request = PartRequest(Bounds(*args.bounds), args.mode, args.tool_id)
    result = check_part(request, read_setup(args.setup))
    print(json.dumps({"step": "check", "outcome": result.outcome, "detail": result.detail}))
    return int(
        result.outcome not in (FeasibilityOutcome.READY, FeasibilityOutcome.WITH_ASSUMPTIONS)
    )


def _check_command(args: argparse.Namespace) -> int:
    command = load_commands().find(args.command)
    allowed = command is not None and command_allowed(
        command, args.status.read_text(encoding="utf-8"), args.service_id
    )
    print(json.dumps({"step": "check_command", "outcome": "allowed" if allowed else "rejected"}))
    return int(not allowed)


def _command(args: argparse.Namespace) -> int:
    try:
        command = load_commands().find(args.command)
        if command is None:
            raise ValueError(f"Unknown machine command: {args.command}")
        arguments = CommandArguments(
            args.axis, float(args.distance_mm) if args.distance_mm is not None else None
        )
        result = dispatch_command(
            command,
            _sender_endpoint(args),
            args.machine_id,
            wait_seconds=args.wait_seconds,
            arguments=arguments,
        )
    except (OSError, ValueError, RecursionError) as error:
        result = DispatchResult(args.command, args.machine_id, diagnostic=str(error))
    if result.diagnostic:
        logger.warning("%s", result.diagnostic)
    print(json.dumps(result.fields(), separators=(",", ":")))
    if result.outcome is VerificationOutcome.PENDING:
        return 4
    return int(result.outcome is not VerificationOutcome.COMPLETED)


def _work_setup_key(args: argparse.Namespace) -> WorkSetupKey:
    return WorkSetupKey(args.setups.expanduser(), args.machine_id, args.name)


def _work_setup_command(args: argparse.Namespace, arguments: CommandArguments) -> DispatchResult:
    command = next(item for item in load_commands().commands if item.accepts_work_xy)
    return dispatch_command(
        command,
        _sender_endpoint(args),
        args.machine_id,
        wait_seconds=_WORK_SETUP_WAIT_SECONDS,
        arguments=arguments,
    )


def _work_setup_action(args: argparse.Namespace) -> int:
    fields: dict[str, object] = {"step": f"setup_{args.action}", "outcome": "rejected"}
    try:
        fields.update(args.work_setup_handler(args))
    except (OSError, ValueError, RecursionError) as error:
        logger.warning("%s", error)
    print(json.dumps(fields, separators=(",", ":")))
    if fields["outcome"] == VerificationOutcome.PENDING:
        return 4
    return int(fields["outcome"] != VerificationOutcome.COMPLETED)


def _work_setup_fields(report: DispatchResult) -> dict[str, object]:
    if report.diagnostic:
        logger.warning("%s", report.diagnostic)
    fields = report.fields()
    del fields["step"]
    return fields


def _save_work_setup(args: argparse.Namespace) -> dict[str, object]:
    key = _work_setup_key(args)
    stock = Bounds(*args.bounds)
    fixtures = None
    if args.fixture is not None:
        fixtures = tuple(Bounds(*bounds) for bounds in args.fixture)
    elif args.no_fixtures:
        fixtures = ()
    report = _work_setup_command(args, CommandArguments())
    fields = _work_setup_fields(report)
    if report.outcome == VerificationOutcome.COMPLETED:
        assert report.verification is not None and report.verification.work_xy is not None
        setup = WorkSetup(
            key.machine_id, key.name, report.verification.work_xy.observed, stock, fixtures
        )
        key.save(setup)
        fields.update(setup=asdict(setup), path=str(key.path))
    return fields


def _show_work_setup(args: argparse.Namespace) -> dict[str, object]:
    key = _work_setup_key(args)
    return {"outcome": "completed", "setup": asdict(key.load()), "path": str(key.path)}


def _activate_work_setup(args: argparse.Namespace) -> dict[str, object]:
    setup = _work_setup_key(args).load()
    if args.shop_setup is not None:
        setup.shop_setup(read_setup(args.shop_setup), setup.origin)
    report = _work_setup_command(args, CommandArguments(work_xy=setup.origin, restore=args.restore))
    fields = _work_setup_fields(report)
    fields["setup"] = asdict(setup)
    if report.outcome == VerificationOutcome.COMPLETED and args.shop_setup is not None:
        assert report.verification is not None and report.verification.work_xy is not None
        try:
            snapshot = setup.shop_setup(
                read_setup(args.shop_setup), report.verification.work_xy.observed
            )
            write_setup(args.shop_setup, snapshot)
        except (OSError, ValueError, RecursionError) as error:
            logger.warning(
                "G54 XY was verified but the shop snapshot could not be updated: %s", error
            )
            fields["outcome"] = VerificationOutcome.FAILED
        else:
            fields["shop_setup"] = str(args.shop_setup)
    return fields


def _setup_options(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(required=True, dest="action")
    save = actions.add_parser("save", help="Save the current measured G54 XY and usable bounds")
    show = actions.add_parser("show", help="Read a saved setup without contacting Sender")
    activate = actions.add_parser("activate", help="Verify a saved setup against the machine")
    for action, handler in (
        (save, _save_work_setup),
        (show, _show_work_setup),
        (activate, _activate_work_setup),
    ):
        action.add_argument("name")
        action.add_argument("--machine-id", required=True)
        action.add_argument("--setups", type=Path, default=work_setup_root())
        action.set_defaults(handler=_work_setup_action, work_setup_handler=handler)
    for action in (save, activate):
        _sender_options(action)
    save.add_argument(
        "--bounds", type=float, nargs=4, required=True, metavar=("X_MIN", "Y_MIN", "X_MAX", "Y_MAX")
    )
    fixtures = save.add_mutually_exclusive_group()
    fixtures.add_argument(
        "--fixture",
        type=float,
        nargs=4,
        action="append",
        metavar=("X_MIN", "Y_MIN", "X_MAX", "Y_MAX"),
    )
    fixtures.add_argument(
        "--no-fixtures",
        action="store_true",
        help="Confirm the usable area has no fixture keep-outs",
    )
    activate.add_argument("--restore", action="store_true", help="Authorize a G54 XY offset change")
    activate.add_argument(
        "--shop-setup", type=Path, help="Update this shop snapshot after verification"
    )


def _sender_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--ssh-host", help="Sender host or alias from OpenSSH configuration")
    parser.add_argument("--sender", type=Path)


def _marker_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--managed", choices=("marker",), help="Use Sender's managed marker run")
    parser.add_argument("--entry-x", type=float, help="First stroke at G54 work X in mm")
    parser.add_argument("--entry-y", type=float, help="First stroke at G54 work Y in mm")
    parser.add_argument("--retract-z", type=float, help="Clearance at G54 work Z in mm")


def _preview_state_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--preview-state",
        type=Path,
        default=work_setup_root().parent / "display" / "preview.sqlite3",
        help="Path to the shared local preview state database",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sentinel-live")
    commands = parser.add_subparsers(required=True)
    compile_parser = commands.add_parser("compile", help="Compile PML or plot a blueprint outline")
    compile_parser.add_argument("input", type=Path)
    compile_parser.add_argument("--mill-ui", type=Path, required=True)
    compile_parser.add_argument("--python", type=Path, required=True)
    compile_parser.add_argument("--jobs", type=Path, required=True)
    target = compile_parser.add_mutually_exclusive_group()
    target.add_argument("--machine", help="Target mill_ui machine profile")
    target.add_argument("--machine-id", help="Physical machine ID in the local registry")
    compile_parser.add_argument("--machine-registry", type=Path, help="Path to shop machines.toml")
    compile_parser.add_argument("--plot", action="store_true", help="Compile a pen program")
    compile_parser.add_argument(
        "--pen", metavar="ID", help="Installed Mill UI pen, required for plots"
    )
    compile_parser.add_argument(
        "--plot-clearance", metavar="MM", type=float, help="Override work Z for pen lifts"
    )
    compile_parser.add_argument("--plot-svg-stroke", metavar="ID", help="Plot this blueprint path")
    setup = compile_parser.add_mutually_exclusive_group()
    setup.add_argument("--shop-setup", type=Path, help="Render using this shop snapshot")
    setup.add_argument("--work-setup", help="Render using a named setup for the selected machine")
    compile_parser.add_argument("--setups", type=Path, default=work_setup_root())
    compile_parser.add_argument(
        "--publish-preview", action="store_true", help="Update the shop display after compile"
    )
    _preview_state_option(compile_parser)
    compile_parser.set_defaults(handler=_compile)

    preview = commands.add_parser("preview", help="Serve or clear the active material preview")
    preview_actions = preview.add_subparsers(required=True)
    serve_preview = preview_actions.add_parser("serve", help="Serve the active preview over HTTP")
    serve_preview.add_argument(
        "--bind", default="127.0.0.1", help="Local IPv4 address to listen on"
    )
    serve_preview.add_argument("--port", type=int, default=8080)
    _preview_state_option(serve_preview)
    serve_preview.set_defaults(handler=_serve_preview)
    clear_preview = preview_actions.add_parser("clear", help="Clear the shop display")
    _preview_state_option(clear_preview)
    clear_preview.set_defaults(handler=_clear_preview)

    review_parser = commands.add_parser(
        "review",
        help="Review the exact artifacts and managed entry for pen plots",
        description="Show the files and target for approval, including the compiled pen setup.",
    )
    review_parser.add_argument("revision", type=Path)
    review_parser.add_argument("--machine-id", required=True)
    review_parser.set_defaults(handler=_review)

    send_parser = commands.add_parser(
        "send",
        help="Submit an approved revision",
        description="Submit an approved revision. Pen plots use Sender's managed marker command.",
    )
    send_parser.add_argument("revision", type=Path)
    send_parser.add_argument("--machine-id", required=True)
    send_parser.add_argument("--approve", metavar="APPROVAL_ID")
    _sender_options(send_parser)
    send_parser.add_argument(
        "--remote-jobs", type=PurePosixPath, help="Private staging root on the Sender host"
    )
    send_parser.add_argument("--wait-seconds", type=float, default=30)
    send_parser.set_defaults(handler=_send)

    reconcile_parser = commands.add_parser(
        "reconcile", help="Read the result of a prior submission"
    )
    reconcile_parser.add_argument("revision", type=Path)
    reconcile_parser.add_argument("--sender", type=Path)
    reconcile_parser.set_defaults(handler=_reconcile)

    verify_parser = commands.add_parser("verify", help="Verify a saved operation reply")
    verify_parser.add_argument("reply", type=Path)
    verify_parser.add_argument("--service-id", required=True)
    verify_parser.add_argument("--operation-id", required=True)
    operation = verify_parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--run-id")
    operation.add_argument("--command")
    _marker_options(verify_parser)
    verify_parser.set_defaults(handler=_verify)

    check_parser = commands.add_parser(
        "check-part", help="Check XY bounds against saved shop setup"
    )
    check_parser.add_argument("setup", type=Path)
    check_parser.add_argument("--bounds", nargs=4, type=float, required=True)
    check_parser.add_argument("--mode", type=PartMode, choices=list(PartMode), required=True)
    check_parser.add_argument("--tool-id")
    check_parser.set_defaults(handler=_check)

    dispatch_parser = commands.add_parser("command", help="Dispatch an explicit machine command")
    dispatch_parser.add_argument("command")
    dispatch_parser.add_argument("--axis", help="Axis selector for the chosen command")
    dispatch_parser.add_argument("--distance-mm", help="Signed jog distance in millimeters")
    dispatch_parser.add_argument("--machine-id", required=True)
    _sender_options(dispatch_parser)
    dispatch_parser.add_argument("--wait-seconds", type=float, default=100)
    dispatch_parser.set_defaults(handler=_command)

    command_parser = commands.add_parser(
        "check-command", help="Check a command against saved status"
    )
    command_parser.add_argument("command")
    command_parser.add_argument("status", type=Path)
    command_parser.add_argument("--service-id", required=True)
    command_parser.set_defaults(handler=_check_command)
    _setup_options(commands.add_parser("setup", help="Save and activate named work setups"))
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(format="%(message)s")
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        result: int = args.handler(args)
    except (ValueError, OSError, RecursionError, sqlite3.Error) as error:
        parser.error(str(error))
    return result
