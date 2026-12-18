import logging
import os
from contextlib import contextmanager
import sys

from . import accounts, arguments, config, doctor, extensions, move_completed, rendering, services, stats, tui, url_inputs, url_redaction, utils
from .errors import JDShError
from .queue_view import normalize_search
from .client import JDClient


def print_help(*, console=None):
    rendering.print_help(console=console)


def cmd_status(device, args, *, console=None):
    state, links = services.download_status(device)
    if getattr(args, "as_json", False):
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

    if args.as_json:
        rendering.render_json(payload)
        return

    rendering.render_show(payload, args.id, console=console)


def cmd_check(device, args, *, console=None):
    if getattr(args, "all_links", False):
        payload = services.check_all_downloads(device)

        if args.as_json:
            rendering.render_json(payload)
        else:
            rendering.render_check_all(payload, console=console)
        return

    try:
        payload = services.check_download(device, args.id, force=getattr(args, "force", False))
    except services.CheckActionError as error:
        payload = error.result
        if args.as_json:
            rendering.render_json(payload)
        else:
            rendering.render_check(payload, console=console)
        raise

    if args.as_json:
        rendering.render_json(payload)
        return

    rendering.render_check(payload, console=console)


def cmd_why(device, args, *, console=None):
    payload = services.explain_download(device, args.id)

    if args.as_json:
        rendering.render_json(payload)
        return

    rendering.render_why(payload, console=console)


def cmd_list(device, args, *, console=None):
    # Accept older embedded callers whose namespace only has the detail flag.
    detail = getattr(args, "detail", False)
    options = {
        "search": normalize_search(getattr(args, "search", None)),
        "states": getattr(args, "state", None) or (),
        "hosts": getattr(args, "host", None) or (),
        "sort": getattr(args, "sort", None),
        "reverse": getattr(args, "reverse", False),
    }
    filtered = options["search"] is not None or bool(options["states"] or options["hosts"])
    as_json = getattr(args, "as_json", False)
    if getattr(args, "packages", False):
        packages = services.list_download_packages(device, **options)
        if as_json:
            rendering.render_json(packages)
            return
        rendering.render_packages(packages, filtered=filtered, console=console)
    else:
        links = services.list_downloads(device, detail=detail, **options)
        if as_json:
            rendering.render_json(links)
            return
        rendering.render_list(links, detail=detail, filtered=filtered, console=console)


def cmd_grabber(device, args, *, console=None):
    detail = getattr(args, "detail", False) or getattr(args, "as_json", False)
    options = {"detail": detail, "search": normalize_search(getattr(args, "search", None)),
               "hosts": getattr(args, "host", None) or (),
               "availability": getattr(args, "availability", None) or (),
               "package_ids": getattr(args, "package", None) or (),
               "job_ids": getattr(args, "job", None) or ()}
    links = services.list_grabber_links(device, **options)
    if getattr(args, "as_json", False):
        rendering.render_json(links)
        return
    filtered = options["search"] is not None or any(bool(options[key]) for key in ("hosts", "availability", "package_ids", "job_ids"))
    rendering.render_grabber(links, detail=detail, filtered=filtered, console=console)


def cmd_add(device, args, *, console=None):
    links = url_inputs.collect_links(
        args.urls,
        file_path=getattr(args, "file", None),
        use_clipboard=args.clipboard,
    )
    job_id = services.add_to_grabber(device, links)
    if args.clipboard:
        rendering.render_message(f"Submitted {len(links)} URL(s) from input/clipboard:", console=console)
        for link in links:
            rendering.render_message(f"  - {link}", console=console)
    rendering.render_message("Submitted links to Grabber. Inspect 'jd grabber', then use 'jd confirm ID', 'jd confirm --package ID', or 'jd confirm --all'. Use 'jd start' to start or resume downloads.", console=console)

    if job_id is not None:
        rendering.render_message(f"Add job ID: {job_id}. Inspect with 'jd grabber --job {job_id}'; crawling may still be in progress.", console=console)
    else:
        rendering.render_message("No usable add job ID was returned. Inspect entries with 'jd grabber'.", console=console)


def cmd_confirm(device, args, *, console=None):
    links, packages = getattr(args, "uuids", None) or (), getattr(args, "package", None) or ()
    all_links = bool(getattr(args, "all_links", False))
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
    label = "package ID" if count == 1 else "package IDs"
    rendering.render_message(f"Submitted confirm request for {count} {label}. Run 'jd ls' to inspect the queue; 'jd start' starts or resumes downloads.", console=console)


def cmd_remove(device, args, *, console=None):
    selection = services.remove_downloads(device, args.uuids, getattr(args, "package", None) or ())
    _render_selection_request("remove", selection, console=console)


def _render_selection_request(action, selection, *, console=None):
    links, packages = len(selection.link_ids), len(selection.package_ids)
    link_label = "link ID" if links == 1 else "link IDs"
    package_label = "package ID" if packages == 1 else "package IDs"
    rendering.render_message(
        f"Submitted {action} request for {links} {link_label} and "
        f"{packages} {package_label}.", console=console,
    )


def cmd_download_action(device, args, *, console=None):
    selection = services.apply_download_action(
        device, args.command, args.uuids, getattr(args, "package", None) or (),
    )
    _render_selection_request(args.command, selection, console=console)


def cmd_download_setting(device, args, *, console=None):
    if args.command == "reset":
        selection = services.reset_downloads(device, args.uuids, args.package or (), confirmed=args.yes)
    elif args.command == "priority":
        selection = services.set_download_priority(device, args.level, args.uuids, args.package or ())
    elif args.command == "rename":
        selection = services.rename_download(device, args.name,
                                            [args.link] if args.link is not None else (),
                                            [args.package] if args.package is not None else ())
    elif args.command == "directory":
        selection = services.set_download_directory(device, args.path, args.package)
    else:
        raise JDShError(f"Unsupported download setting: {args.command}")
    _render_selection_request(args.command, selection, console=console)


def cmd_replace(device, args, *, console=None):
    services.replace_download(device, args.uuid, args.url)
    rendering.render_message("Replacement URL added and original queue entry removed.", console=console)


def cmd_simple(device, args, *, console=None):
    cmds = {
        'start': services.start_downloads,
        'stop': services.stop_downloads,
        'clear': services.clear_finished_downloads
    }
    cmds[args.command](device)
    rendering.render_message(f"Command executed: {args.command}", console=console)


def cmd_pause(device, args, *, console=None):
    paused = getattr(args, "state", "on") == "on"
    services.pause_downloads(device, paused=paused)
    rendering.render_message("Command executed: pause" if paused else "Command executed: unpause", console=console)


def cmd_accounts(device, args, *, console=None):
    for action in ("refresh", "enable", "disable"):
        ids = getattr(args, action, None)
        if ids:
            submitted = accounts.apply_account_action(device, action, ids)
            noun = "account ID" if len(submitted) == 1 else "account IDs"
            rendering.render_message(f"Submitted account {action} request for {len(submitted)} {noun}.", console=console)
            return
    items = accounts.list_accounts(device)
    if getattr(args, "as_json", False):
        rendering.render_json(items)
        return
    rendering.render_accounts(items, console=console)


def cmd_extensions(device, args, *, console=None):
    if args.action == "install":
        payload = extensions.install_extension(device, args.id, restart=getattr(args, "restart", False))
    elif args.action in ("enable", "disable"):
        payload = extensions.set_extension_enabled(device, args.id, args.action == "enable")
    else:
        payload = extensions.get_extension_status(device, args.id)
        payload["enabled"] = None
        if payload["installed"]:
            try:
                payload["enabled"] = extensions.get_extension_enabled(device, args.id)
            except Exception:
                payload["enabled"] = None  # unknown: do not fail the install check

    if getattr(args, "as_json", False):
        rendering.render_json(payload)
        return
    rendering.render_extension(payload, console=console)


def cmd_move_completed(device, args, *, console=None):
    if getattr(args, "disable", False):
        payload = move_completed.disable_move_completed(device)
    elif getattr(args, "incomplete", None) is not None and getattr(args, "completed", None) is not None:
        payload = move_completed.configure_move_completed(
            device,
            args.incomplete,
            args.completed,
            set_default_folder=not getattr(args, "keep_default", False),
            preserve_history=not getattr(args, "keep_cleanup", False),
            include_archives=getattr(args, "include_archives", False),
        )
    else:
        payload = move_completed.get_move_completed_status(device)

    if getattr(args, "as_json", False):
        rendering.render_json(payload)
        return
    rendering.render_move_completed(payload, console=console)


def cmd_version(device, args, *, console=None):
    rendering.render_message(f"JDSH v{config.VERSION}", console=console)
    try:
        revision = services.core_revision(device)
    except Exception:
        logging.getLogger(__name__).debug("Core version unavailable", exc_info=True)
        revision = "Unknown"
    rendering.render_message(f"JD Core: {revision}", console=console)


def cmd_doctor(args, *, console=None):
    report = doctor.run_doctor(client_factory=JDClient)
    if getattr(args, "as_json", False):
        rendering.render_json(report)
    else:
        rendering.render_doctor(report, console=console)
    if not report["ok"]:
        raise SystemExit(1)


def _parse_args(argv):
    """Compatibility entry point; argument parsing lives in arguments."""
    return arguments.parse_args(argv)


def _execute(action, *args):
    """Present operation failures at the CLI boundary; preserve parser exits."""
    try:
        return action(*args)
    except Exception as e:
        logging.getLogger(__name__).debug("Command failed", exc_info=True)
        print(f"Error: {utils.sanitize_terminal_text(e, keep_newlines=False)}", file=sys.stderr)
        raise SystemExit(1) from e


def _main(argv, console=None):
    if argv in (["-h"], ["--help"]):
        print_help(console=console)
        return
    args = _parse_args(argv) if argv else None
    if args is not None and args.command in ["help", None]:
        print_help(console=console)
        return
    if args is not None and args.command == "doctor":
        cmd_doctor(args, console=console)
        return

    settings = config.load_settings()
    client = JDClient(settings)
    device = client.connect()
    if args is None:
        tui.run(client, console=console)
        return

    actions = {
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
        'version': cmd_version,
    }
    handler = actions.get(args.command)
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
        _execute(_main, sys.argv[1:] if argv is None else list(argv), console)


if __name__ == "__main__":
    main()
