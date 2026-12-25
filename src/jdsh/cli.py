import logging
import os
from contextlib import contextmanager
from pathlib import Path
import sys

from . import accounts, arguments, captcha, config, connection_limits, doctor, extensions, move_completed, queue_editing, rendering, services, speed_limit, stats, tui, url_inputs, url_redaction, utils
from .errors import JDShError
from .queue_view import normalize_search
from .client import JDClient


def _emit(args, payload, renderer, **kwargs):
    """Print ``payload`` as JSON when ``--json`` was given, else render it."""
    if args.as_json:
        rendering.render_json(payload)
    else:
        renderer(payload, **kwargs)


def _count_label(count, noun):
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def cmd_status(device, args, *, console=None):
    state, links = services.download_status(device)
    if args.as_json:
        active, enabled_unfinished = stats.partition_links(links)
        summary = stats.summarize_transfers(active)
        rendering.render_json({
            "state": state,
            "activeCount": len(active),
            "queuedEnabledUnfinishedCount": len(enabled_unfinished),
            "speed": summary.speed,
            "bytesLoaded": summary.loaded,
            "bytesTotal": summary.total,
            "bytesRemaining": summary.remaining,
            "active": [url_redaction.redact_link_record(link) for link in active],
        })
        return
    rendering.render_status(state, links, console=console)


def cmd_show(device, args, *, console=None):
    payload = services.show_download(device, args.id)
    _emit(args, payload, rendering.render_show, link_id=args.id, console=console)


def cmd_check(device, args, *, console=None):
    if args.all_links:
        payload = services.check_all_downloads(device)
        _emit(args, payload, rendering.render_check_all, console=console)
        return

    try:
        payload = services.check_download(device, args.id, force=args.force)
    except services.CheckActionError as error:
        _emit(args, error.result, rendering.render_check, console=console)
        raise
    _emit(args, payload, rendering.render_check, console=console)


def cmd_why(device, args, *, console=None):
    payload = services.explain_download(device, args.id)
    _emit(args, payload, rendering.render_why, console=console)


def cmd_list(device, args, *, console=None):
    options = {
        "search": normalize_search(args.search),
        "states": args.state or (),
        "hosts": args.host or (),
        "sort": args.sort,
        "reverse": args.reverse,
    }
    filtered = options["search"] is not None or bool(options["states"] or options["hosts"])
    if args.packages:
        packages = services.list_download_packages(device, **options)
        _emit(args, packages, rendering.render_packages, filtered=filtered, console=console)
    else:
        links = services.list_downloads(device, detail=args.detail, **options)
        _emit(args, links, rendering.render_list, detail=args.detail, filtered=filtered, console=console)


def cmd_grabber(device, args, *, console=None):
    detail = args.detail or args.as_json
    options = {"detail": detail, "search": normalize_search(args.search),
               "hosts": args.host or (),
               "availability": args.availability or (),
               "package_ids": args.package or (),
               "job_ids": args.job or ()}
    links = services.list_grabber_links(device, **options)
    filtered = options["search"] is not None or any(bool(options[key]) for key in ("hosts", "availability", "package_ids", "job_ids"))
    _emit(args, links, rendering.render_grabber, detail=detail, filtered=filtered, console=console)


def cmd_add(device, args, *, console=None):
    links = url_inputs.collect_links(
        args.urls,
        file_path=args.file,
        use_clipboard=args.clipboard,
    )
    job_id = services.add_to_grabber(device, links)
    if args.clipboard:
        rendering.render_message(f"Submitted {len(links)} URL(s) from input/clipboard:", console=console)
        for link in links:
            rendering.render_message(f"  - {url_redaction.redact_url_credentials(link)}", console=console)
    rendering.render_message("Submitted links to Grabber. Inspect 'jd grabber', then use 'jd confirm ID', 'jd confirm --package ID', or 'jd confirm --all'. Use 'jd start' to start or resume downloads.", console=console)

    if job_id is not None:
        rendering.render_message(f"Add job ID: {job_id}. Inspect with 'jd grabber --job {job_id}'; crawling may still be in progress.", console=console)
    else:
        rendering.render_message("No usable add job ID was returned. Inspect entries with 'jd grabber'.", console=console)


def cmd_confirm(device, args, *, console=None):
    links, packages = args.uuids or (), args.package or ()
    all_links = args.all_links
    if all_links and (links or packages):
        raise JDShError("--all cannot be combined with link IDs or --package ID")
    if links or packages:
        selection = services.confirm_grabber_selection(device, links, packages)
        _render_selection_request("confirm", selection, console=console)
        rendering.render_message("Use jd ls to inspect the queue; jd start starts or resumes the controller.", console=console)
        return
    if not all_links:
        raise JDShError("confirm requires link IDs, --package ID, or --all")
    count = services.confirm_grabber(device)
    if not count:
        rendering.render_message("No pending packages.", console=console)
        return
    rendering.render_message(f"Submitted confirm request for {_count_label(count, 'package ID')}. Run 'jd ls' to inspect the queue; 'jd start' starts or resumes downloads.", console=console)


def cmd_remove(device, args, *, console=None):
    selection = services.remove_downloads(device, args.uuids, args.package or ())
    _render_selection_request("remove", selection, console=console)


def _render_selection_request(action, selection, *, console=None):
    links = _count_label(len(selection.link_ids), "link ID")
    packages = _count_label(len(selection.package_ids), "package ID")
    rendering.render_message(f"Submitted {action} request for {links} and {packages}.", console=console)


def cmd_download_action(device, args, *, console=None):
    if getattr(args, "grabber", False):
        selection = queue_editing.set_grabber_enabled(
            device, args.command == "enable", args.uuids, args.package or ())
    else:
        selection = services.apply_download_action(
            device, args.command, args.uuids, args.package or (),
        )
    _render_selection_request(args.command, selection, console=console)


def cmd_download_setting(device, args, *, console=None):
    if args.command == "reset":
        selection = services.reset_downloads(device, args.uuids, args.package or (), confirmed=args.yes)
    elif args.command == "priority":
        selection = services.set_download_priority(device, args.level, args.uuids, args.package or (),
                                                   grabber=args.grabber)
    elif args.command == "rename":
        selection = services.rename_download(device, args.name,
                                            [args.link] if args.link is not None else (),
                                            [args.package] if args.package is not None else (),
                                            grabber=args.grabber)
    elif args.command == "directory":
        selection = services.set_download_directory(device, args.path, args.package, grabber=args.grabber)
    else:
        raise JDShError(f"Unsupported download setting: {args.command}")
    _render_selection_request(args.command, selection, console=console)


def cmd_replace(device, args, *, console=None):
    print("Checking the replacement URL before removing the original...", file=sys.stderr)
    try:
        services.replace_download(device, args.uuid, args.url)
    except KeyboardInterrupt:
        print("Replace interrupted. The original and the replacement may be in "
              "'jd grabber' or 'jd ls'; inspect both before retrying.", file=sys.stderr)
        raise
    rendering.render_message("Replacement is online and queued; original queue entry removed.", console=console)


def cmd_simple(device, args, *, console=None):
    cmds = {
        'start': services.start_downloads,
        'stop': services.stop_downloads,
        'clear': services.clear_finished_downloads
    }
    cmds[args.command](device)
    rendering.render_message(f"Command executed: {args.command}", console=console)


def cmd_pause(device, args, *, console=None):
    paused = args.state == "on"
    services.pause_downloads(device, paused=paused)
    rendering.render_message("Command executed: pause" if paused else "Command executed: unpause", console=console)


def cmd_accounts(device, args, *, console=None):
    for action in ("refresh", "enable", "disable"):
        ids = getattr(args, action)
        if ids:
            submitted = accounts.apply_account_action(device, action, ids)
            count = _count_label(len(submitted), "account ID")
            rendering.render_message(f"Submitted account {action} request for {count}.", console=console)
            return
    items = accounts.list_accounts(device)
    _emit(args, items, rendering.render_accounts, console=console)


def cmd_extensions(device, args, *, console=None):
    if args.action == "install":
        payload = extensions.install_extension(device, args.id, restart=args.restart)
    elif args.action in ("enable", "disable"):
        payload = extensions.set_extension_enabled(device, args.id, args.action == "enable")
    else:
        payload = extensions.describe_extension(device, args.id)

    _emit(args, payload, rendering.render_extension, console=console)


def cmd_move_completed(device, args, *, console=None):
    if args.disable:
        payload = move_completed.disable_move_completed(device)
    elif args.incomplete is not None and args.completed is not None:
        payload = move_completed.configure_move_completed(
            device,
            args.incomplete,
            args.completed,
            set_default_folder=not args.keep_default,
            preserve_history=not args.keep_cleanup,
            include_archives=args.include_archives,
            after_extraction=args.after_extraction,
        )
    else:
        payload = move_completed.get_move_completed_status(device)

    _emit(args, payload, rendering.render_move_completed, console=console)


def cmd_limit(device, args, *, console=None):
    if args.speed is None:
        payload = speed_limit.get_speed_limit(device)
    else:
        payload = speed_limit.set_speed_limit(device, args.speed)
    _emit(args, payload, rendering.render_speed_limit, console=console)


def cmd_extraction(device, args, *, console=None):
    if args.action == "start":
        count = services.start_extraction(device, args.ids, args.package or ())
        message = (f"Queued {_count_label(count, 'extraction job')}." if count
                   else "No extraction was queued: no complete archive in the selection.")
        rendering.render_message(message, console=console)
    elif args.action == "cancel":
        services.cancel_extraction(device, args.ids[0])
        rendering.render_message("Cancelled the extraction.", console=console)
    else:
        _emit(args, services.extraction_queue(device), rendering.render_extraction, console=console)


def cmd_unskip(device, args, *, console=None):
    selection = queue_editing.unskip(device, args.uuids, args.package or ())
    _render_selection_request("unskip", selection, console=console)


def cmd_move(device, args, *, console=None):
    if args.package:
        moved = queue_editing.move_packages(device, args.package, after=args.after, grabber=args.grabber)
        label = _count_label(len(moved), "package")
    else:
        moved = queue_editing.move_links(device, args.uuids, args.to, after=args.after, grabber=args.grabber)
        label = _count_label(len(moved), "link")
    rendering.render_message(f"Submitted move request for {label}.", console=console)


def cmd_stopmark(device, args, *, console=None):
    if args.clear:
        queue_editing.clear_stop_mark(device)
        rendering.render_message("Submitted stop mark removal.", console=console)
    elif args.id is not None:
        queue_editing.set_stop_mark(device, args.id)
        rendering.render_message(f"Submitted stop mark on link {args.id}.", console=console)
    else:
        _emit(args, queue_editing.stop_mark(device), rendering.render_stop_mark, console=console)


def cmd_connections(device, args, *, console=None):
    changes = {"max_downloads": args.max_downloads, "per_host": args.per_host, "chunks": args.chunks}
    if any(value is not None for value in changes.values()):
        payload = connection_limits.set_connection_limits(device, **changes)
    else:
        payload = connection_limits.get_connection_limits(device)
    _emit(args, payload, rendering.render_connections, console=console)


def cmd_captcha(device, args, *, console=None):
    if args.action == "list":
        _emit(args, captcha.list_captchas(device), rendering.render_captchas, console=console)
        return
    captcha_id = args.values[0]
    if args.action == "save":
        kind = captcha.save_captcha_image(device, captcha_id, args.values[1])
        rendering.render_message(f"Saved {kind} captcha image to {utils.sanitize_terminal_text(args.values[1], keep_newlines=False)}", console=console)
    elif args.action == "solve":
        captcha.solve_captcha(device, captcha_id, args.values[1])
        rendering.render_message("Submitted the captcha answer.", console=console)
    elif args.action == "skip":
        captcha.skip_captcha(device, captcha_id)
        rendering.render_message("Submitted the captcha skip request.", console=console)


def cmd_version(device, args, *, console=None):
    """``device`` is None when JDownloader cannot be reached."""
    rendering.render_message(f"JDSH v{config.VERSION}", console=console)
    try:
        revision = services.core_revision(device)
    except Exception:
        logging.getLogger(__name__).debug("Core version unavailable", exc_info=True)
        revision = "Unknown"
    rendering.render_message(f"JD Core: {revision}", console=console)


def cmd_doctor(args, *, settings_path=None, console=None):
    report = doctor.run_doctor(client_factory=JDClient, settings_path=settings_path)
    _emit(args, report, rendering.render_doctor, console=console)
    if not report["ok"]:
        raise SystemExit(1)


# Every command in ``arguments`` except help and doctor, which need no device.
_HANDLERS = {
    'status': cmd_status,
    'list': cmd_list, 'ls': cmd_list,
    'show': cmd_show,
    'why': cmd_why,
    'check': cmd_check,
    'grabber': cmd_grabber, 'confirm': cmd_confirm,
    'add': cmd_add, 'remove': cmd_remove, 'rm': cmd_remove,
    'replace': cmd_replace, 'start': cmd_simple,
    'stop': cmd_simple, 'pause': cmd_pause, 'clear': cmd_simple,
    'accounts': cmd_accounts,
    'extensions': cmd_extensions,
    'enable': cmd_download_action, 'disable': cmd_download_action,
    'resume': cmd_download_action, 'force': cmd_download_action,
    'reset': cmd_download_setting, 'priority': cmd_download_setting,
    'rename': cmd_download_setting, 'directory': cmd_download_setting,
    'move-completed': cmd_move_completed,
    'limit': cmd_limit,
    'extraction': cmd_extraction,
    'captcha': cmd_captcha,
    'unskip': cmd_unskip,
    'move': cmd_move,
    'stopmark': cmd_stopmark,
    'connections': cmd_connections,
    'version': cmd_version,
}


def _execute(action, *args):
    """Present operation failures at the CLI boundary; preserve parser exits."""
    try:
        return action(*args)
    except Exception as e:
        logging.getLogger(__name__).debug("Command failed", exc_info=True)
        print(f"Error: {utils.sanitize_terminal_text(e, keep_newlines=False)}", file=sys.stderr)
        raise SystemExit(1) from e


def _split_config(argv):
    """Take a leading ``--config PATH`` off argv; it applies to every command."""
    settings_path = None
    while argv and (argv[0] == "--config" or argv[0].startswith("--config=")):
        if argv[0] == "--config":
            value, argv = (argv[1] if len(argv) > 1 else ""), argv[2:]
        else:
            value, argv = argv[0].partition("=")[2], argv[1:]
        if not value:
            print("jd: error: --config requires a file path", file=sys.stderr)
            raise SystemExit(2)
        settings_path = Path(value).expanduser()
    return settings_path, argv


def _main(argv, console=None):
    settings_path, argv = _split_config(argv)
    if argv in (["-V"], ["--version"]):
        rendering.render_message(f"JDSH v{config.VERSION}", console=console)
        return
    if argv in (["-h"], ["--help"]):
        rendering.print_help(console=console)
        return
    args = arguments.parse_args(argv) if argv else None
    if args is not None and args.command in ["help", None]:
        rendering.print_help(console=console)
        return
    if args is not None and args.command == "doctor":
        cmd_doctor(args, settings_path=settings_path, console=console)
        return
    if args is not None and args.command == "version":
        # Only an unreachable JDownloader is tolerated; bad settings stay errors.
        settings = config.load_settings(settings_path)
        try:
            device = JDClient(settings).connect()
        except JDShError:
            logging.getLogger(__name__).debug("Version without a connection", exc_info=True)
            device = None
        cmd_version(device, args, console=console)
        return

    settings = config.load_settings(settings_path)
    client = JDClient(settings)
    device = client.connect()
    if args is None:
        tui.run(client, console=console)
        return

    handler = _HANDLERS.get(args.command)
    if handler is None:
        raise JDShError(f"Unsupported command: {args.command}")
    handler(device, args, console=console)


@contextmanager
def _debug_logging():
    """Enable only JDSH debug output and restore embedding application's logger."""
    if os.environ.get("JDSH_DEBUG") != "1":
        yield
        return
    logger = logging.getLogger("jdsh")
    previous_level, previous_propagate = logger.level, logger.propagate
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        yield
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


def main(argv=None, *, console=None):
    with _debug_logging():
        try:
            _execute(_main, sys.argv[1:] if argv is None else list(argv), console)
        except KeyboardInterrupt as e:
            logging.getLogger(__name__).debug("Command interrupted", exc_info=True)
            print("Interrupted. Requests already sent to JDownloader are not undone.", file=sys.stderr)
            raise SystemExit(130) from e


if __name__ == "__main__":
    main()
