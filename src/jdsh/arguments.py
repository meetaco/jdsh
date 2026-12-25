"""Command definitions and argument validation, independent of CLI execution."""

import argparse
from typing import Sequence

from .accounts import account_id
from .connection_limits import count_value, per_host_value
from .extensions import extension_id
from .grabber_view import AVAILABILITIES
from .speed_limit import speed_value
from .move_completed import validate_directory_pair
from .queue_options import LINK_STATES, SORT_KEYS
from .download_selection import SELECTION_OPTION_COMMANDS, download_id
from .download_values import nonblank_text, priority_value, rename_value, directory_value


class _SingleTarget(argparse.Action):
    def __call__(self, parser, namespace, value, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "specify exactly one target ID")
        setattr(namespace, self.dest, value)


def _value_type(validate):
    def parse(value):
        try:
            return validate(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return parse


def _validate_list(args, error):
    if any(not host.strip() for host in (args.host or ())):
        error("--host requires a nonempty host name")
    if args.reverse and args.sort is None:
        error("--reverse requires --sort")
    if args.packages and args.detail:
        error("--packages and --detail cannot be combined; use jd ls -d for raw link details")


def _validate_check(args, error):
    if args.id is None and not args.all_links:
        error("jd check requires <id> or --all")
    if args.id is not None and args.all_links:
        error("jd check accepts either <id> or --all, not both")
    if args.force and args.all_links:
        error("jd check --force requires a single link ID and cannot be combined with --all")


def _define_inspection_commands(command):
    p_status = command("status", "Show a static snapshot of the download queue.")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Print status snapshot as JSON")

    p_ls = command("list", 'List downloads with availability and reason.', aliases=["ls"], validate=_validate_list)
    p_ls.add_argument("-d", "--detail", action="store_true", help="Show detailed link information")
    p_ls.add_argument("--search", metavar="TEXT", help="Case-insensitive name substring; package names also match in --packages view")
    p_ls.add_argument("--state", action="append", type=str.upper, choices=LINK_STATES, default=None, help="Filter by diagnostic state; repeat to match any listed state")
    p_ls.add_argument("--host", action="append", default=None, metavar="HOST", help="Case-insensitive exact host; repeat to match any listed host")
    p_ls.add_argument("--sort", choices=SORT_KEYS, help="Sort ascending; unknown values stay last")
    p_ls.add_argument("--reverse", action="store_true", help="Sort descending (requires --sort)")
    p_ls.add_argument("--packages", action="store_true", help="Summarize matched links by package, including matched/total link counts")
    p_ls.add_argument("--json", action="store_true", dest="as_json", help="Print listed links or package summaries as JSON")

    p_show = command("show", 'Show raw link, package, URL, and diagnosis details.')
    p_show.add_argument("id", type=int, help="Download link ID shown by jd ls")
    p_show.add_argument("--json", action="store_true", dest="as_json", help="Print combined raw API data as JSON")

    p_why = command("why", 'Explain why a download is not progressing.')
    p_why.add_argument("id", type=int, help="Download link ID shown by jd ls")
    p_why.add_argument("--json", action="store_true", dest="as_json", help="Print diagnosis and source evidence as JSON")

    p_check = command("check", 'Refresh availability; --force resumes and forces an idle, unfinished, online link.', validate=_validate_check)
    p_check.add_argument("id", nargs="?", type=int, help="Download link ID shown by jd ls")
    p_check.add_argument(
        "--all",
        action="store_true",
        dest="all_links",
        help="Queue a fresh online-status check for every download link",
    )
    p_check.add_argument("--json", action="store_true", dest="as_json", help="Print check result as JSON")
    p_check.add_argument("--force", action="store_true", help="Resume and force the link if it is online, unfinished, and idle")


def _validate_grabber(args, error):
    if any(not host.strip() for host in (args.host or ())):
        error("--host requires a nonempty host name")


def _validate_confirm(args, error):
    if args.all_links and (args.uuids or args.package):
        error("--all cannot be combined with link IDs or --package ID")
    if not args.all_links and not args.uuids and not args.package:
        error("requires link IDs, --package ID, or --all; inspect pending entries with 'jd grabber'")


def _define_grabber_commands(command):
    p_gr = command("grabber", 'Inspect pending LinkGrabber links; filters only affect this listing.', allow_abbrev=False, validate=_validate_grabber)
    p_gr.add_argument("-d", "--detail", action="store_true", help="Show detailed link information")

    p_gr.add_argument("--search", metavar="TEXT", help="Case-insensitive link name substring")
    p_gr.add_argument("--host", action="append", metavar="HOST", help="Case-insensitive exact host (outer whitespace ignored); repeat to match any host")
    p_gr.add_argument("--availability", action="append", type=str.upper, choices=AVAILABILITIES, help="JD availability; repeated values match any")
    p_gr.add_argument("--package", action="append", type=_value_type(download_id), metavar="ID", help="LinkGrabber package ID; repeat for multiple packages")
    p_gr.add_argument("--job", action="append", type=_value_type(download_id), metavar="ID", help="Add job ID returned by jd add; repeat for multiple jobs")
    p_gr.add_argument("--json", action="store_true", dest="as_json", help="Print queried link records as JSON (includes URLs and detail fields)")

    p_confirm = command("confirm", 'Move selected LinkGrabber links/packages to the queue; requires link IDs, --package ID, or --all. Does not explicitly start the controller; JD auto-start settings may apply.', allow_abbrev=False, validate=_validate_confirm)
    p_confirm.add_argument("uuids", nargs="*", type=_value_type(download_id), metavar="ID", help="LinkGrabber link ID shown by jd grabber")
    p_confirm.add_argument("--package", action="append", type=_value_type(download_id), metavar="ID", help="LinkGrabber package ID shown by jd grabber; repeat for multiple packages")
    p_confirm.add_argument("--all", action="store_true", dest="all_links", help="Explicitly select all pending packages; cannot be combined with IDs")


def _validate_accounts(args, error):
    if args.as_json and (args.refresh or args.enable or args.disable):
        error("--json cannot be combined with --refresh, --enable, or --disable")


def _validate_captcha(args, error):
    expected = {"list": 0, "save": 2, "solve": 2, "skip": 1}[args.action]
    if len(args.values) != expected:
        usage = {"list": "no arguments", "save": "ID PATH", "solve": "ID ANSWER", "skip": "ID"}[args.action]
        error(f"{args.action} takes {usage}")
    if args.as_json and args.action != "list":
        error("--json is only valid with list")
    if args.values:
        try:
            args.values[0] = download_id(args.values[0])
        except ValueError as invalid:
            error(str(invalid))


def _validate_extraction(args, error):
    targets = args.ids or args.package
    if args.action == "list" and targets:
        error("list takes no IDs")
    if args.action == "start" and not targets:
        error("start requires link IDs or --package ID")
    if args.action == "cancel" and (len(args.ids) != 1 or args.package):
        error("cancel takes exactly one CONTROLLER_ID")
    if args.as_json and args.action != "list":
        error("--json is only valid with list")


def _validate_connections(args, error):
    changes = (args.max_downloads, args.per_host, args.chunks)
    if args.as_json and any(value is not None for value in changes):
        error("--json cannot be combined with changes")


def _define_monitoring_commands(command):
    p_limit = command("limit", "Show or set the global download speed limit on the JDownloader machine.")
    p_limit.add_argument("speed", nargs="?", type=_value_type(speed_value), metavar="SPEED", help="Per second, such as 500k or 2M (1024-based); 'off' removes the limit")
    p_limit.add_argument("--json", action="store_true", dest="as_json", help="Print the limit as JSON")

    p_extraction = command("extraction", "List archives being extracted or waiting, or start and cancel extraction.", allow_abbrev=False, validate=_validate_extraction)
    p_extraction.add_argument("action", nargs="?", default="list", choices=("list", "start", "cancel"), help="list (default), start [ID...] [--package ID], or cancel CONTROLLER_ID")
    p_extraction.add_argument("ids", nargs="*", type=_value_type(download_id), metavar="ID", help="Link IDs for start, or one controller ID for cancel")
    p_extraction.add_argument("--package", action="append", type=_value_type(download_id), metavar="ID", help="With start: package ID; repeat for multiple packages")
    p_extraction.add_argument("--json", action="store_true", dest="as_json", help="Print the extraction queue as JSON")

    p_connections = command("connections", "Show or set how many downloads and connections JDownloader opens at once.", allow_abbrev=False, validate=_validate_connections)
    p_connections.add_argument("--max", type=_value_type(count_value), dest="max_downloads", metavar="N", help="Simultaneous downloads (1-20)")
    p_connections.add_argument("--per-host", type=_value_type(per_host_value), metavar="N|off", help="Simultaneous downloads per host (1-20), or 'off' for no limit")
    p_connections.add_argument("--chunks", type=_value_type(count_value), metavar="N", help="Connections per file (1-20)")
    p_connections.add_argument("--json", action="store_true", dest="as_json", help="Print the settings as JSON")

    p_captcha = command("captcha", "List, save, answer or skip pending captchas. JDownloader only lists a captcha while one of its solvers is waiting on it, such as with My.JDownloader connected.", validate=_validate_captcha)
    p_captcha.add_argument("action", nargs="?", default="list", choices=("list", "save", "solve", "skip"), help="list (default), save ID PATH, solve ID ANSWER, or skip ID")
    p_captcha.add_argument("values", nargs="*", metavar="VALUE", help="Arguments of the action")
    p_captcha.add_argument("--json", action="store_true", dest="as_json", help="Print the captcha list as JSON")


def _define_controller_commands(command):
    command("start", 'Start or resume the download controller.')
    command("stop", 'Stop the download controller.')
    p_pause = command("pause", 'Pause or unpause the download controller (default: on).')
    p_pause.add_argument(
        "state",
        nargs="?",
        choices=("on", "off"),
        default="on",
        type=str.lower,
        help="Whether to pause ('on', default) or unpause ('off') downloads",
    )
    command("clear", 'Remove finished links from the queue; downloaded files are kept.')
    p_accounts = command("accounts", 'List or manage JDownloader hoster accounts without printing credentials.', allow_abbrev=False, validate=_validate_accounts)
    account_ops = p_accounts.add_mutually_exclusive_group()
    account_ops.add_argument("--refresh", nargs="+", action="extend", type=_value_type(account_id), metavar="ID", help="Refresh status for the given account IDs")
    account_ops.add_argument("--enable", nargs="+", action="extend", type=_value_type(account_id), metavar="ID", help="Enable the given account IDs")
    account_ops.add_argument("--disable", nargs="+", action="extend", type=_value_type(account_id), metavar="ID", help="Disable the given account IDs")
    p_accounts.add_argument("--json", action="store_true", dest="as_json", help="Print account list as JSON (credentials omitted)")
    command("version", 'Show JDSH and JDownloader core versions.')
    p_doctor = command("doctor", 'Diagnose local JDSH configuration and JDownloader connectivity.')
    p_doctor.add_argument("--json", action="store_true", dest="as_json", help="Print diagnostic report as JSON")
    command("help", 'Show the command overview.')


def _validate_add(args, error):
    if not args.urls and not args.clipboard and args.file is None:
        error("jd add requires at least one URL, --clipboard, or --file")


def _define_add_command(command):
    p_add = command("add", 'Add URLs to LinkGrabber from arguments, a UTF-8 file, or the macOS clipboard. Inspect jd grabber, then use jd confirm ID, jd confirm --package ID, or jd confirm --all. Use jd start to start or resume the controller.', validate=_validate_add)
    p_add.add_argument("--clipboard", action="store_true", help="Add links from the macOS clipboard")
    p_add.add_argument("-f", "--file", metavar="PATH", help="Read a UTF-8 text file containing one URL per line")
    p_add.add_argument("urls", nargs="*", metavar="URL", help="URLs to add; can be combined with --file and --clipboard")


def _validate_selection(args, error):
    if not args.uuids and not args.package:
        error("requires download link IDs or --package ID")


def _validate_move(args, error):
    if args.package:
        if args.uuids or args.to is not None:
            error("--package moves whole packages; it cannot be combined with link IDs or --to")
    elif not args.uuids or args.to is None:
        error("requires link IDs with --to PACKAGE_ID, or --package ID")
    if args.after is not None and args.after in (args.package or args.uuids):
        error("--after cannot be one of the items being moved")


def _validate_stopmark(args, error):
    if args.id is not None and args.clear:
        error("give either LINK_ID or --clear, not both")
    if args.as_json and (args.id is not None or args.clear):
        error("--json cannot be combined with changes")


def _validate_reset(args, error):
    _validate_selection(args, error)
    if not args.yes:
        error("reset can delete existing files and discard progress; supply --yes to acknowledge")


def _validate_rename(args, error):
    try:
        rename_value(args.name, package=args.package is not None)
    except ValueError as invalid:
        error(str(invalid))


def _define_selection_commands(command):
    def selection_options(target):
        target.allow_abbrev = False
        target.add_argument("uuids", nargs="*", type=_value_type(download_id), metavar="ID", help="Download link IDs shown by jd ls")
        target.add_argument("--package", action="append", type=_value_type(download_id), default=None, metavar="ID", help="Package ID shown by jd ls --packages; repeat for multiple packages")

    descriptions = {
        "enable": "Enable selected download links or packages. Does not start the controller.",
        "disable": "Disable selected download links or packages.",
        "resume": "Ask JDownloader to resume selected links or packages. Does not explicitly start the controller.",
        "force": "Ask JDownloader to force selected links or packages to download; this may start downloads.",
    }
    def grabber_option(target):
        target.add_argument("--grabber", action="store_true", help="Act on pending LinkGrabber entries instead of the download queue")

    for name, description in descriptions.items():
        target = command(name, description, validate=_validate_selection)
        selection_options(target)
        if name in ("enable", "disable"):
            grabber_option(target)
    selection_options(command("unskip", "Clear the skipped state of selected links or packages. Does not start the controller.", validate=_validate_selection))

    p_move = command("move", "Reorder the queue: move links into a package (--to), or move whole packages (--package). Without --after they go to the top.", allow_abbrev=False, validate=_validate_move)
    p_move.add_argument("uuids", nargs="*", type=_value_type(download_id), metavar="ID", help="Link IDs to move into the --to package")
    p_move.add_argument("--to", type=_value_type(download_id), metavar="PACKAGE_ID", help="Destination package for the links")
    p_move.add_argument("--package", action="append", type=_value_type(download_id), metavar="ID", help="Package ID to reorder; repeat for multiple packages")
    p_move.add_argument("--after", type=_value_type(download_id), metavar="ID", help="Place after this link (with --to) or package (with --package)")
    grabber_option(p_move)

    p_stopmark = command("stopmark", "Show, set or clear the link after which JDownloader stops downloading.", allow_abbrev=False, validate=_validate_stopmark)
    p_stopmark.add_argument("id", nargs="?", type=_value_type(download_id), metavar="LINK_ID", help="Set the stop mark on this download link")
    p_stopmark.add_argument("--clear", action="store_true", help="Remove the stop mark")
    p_stopmark.add_argument("--json", action="store_true", dest="as_json", help="Print the stop mark as JSON")
    p_rm = command("remove", "Remove selected links or packages from the download queue; downloaded files are kept.", aliases=["rm"], validate=_validate_selection)
    selection_options(p_rm)

    p_reset = command("reset", "Reset selected downloads. JDownloader may delete existing files and discard progress; --yes is required.", allow_abbrev=False, validate=_validate_reset)
    selection_options(p_reset)
    p_reset.add_argument("--yes", action="store_true", help="Acknowledge that reset can delete existing files and discard download progress")

    p_priority = command("priority", "Set priority for selected links or packages; lowercase levels are accepted.", allow_abbrev=False, validate=_validate_selection)
    p_priority.add_argument("level", type=_value_type(priority_value), metavar="LEVEL", help="HIGHEST, HIGHER, HIGH, DEFAULT, LOW, LOWER, or LOWEST")
    selection_options(p_priority)
    grabber_option(p_priority)

    p_rename = command("rename", "Rename one link or package; link renaming can also rename an existing downloaded file.", allow_abbrev=False, validate=_validate_rename)
    p_rename.add_argument("name", type=_value_type(nonblank_text), metavar="NAME", help="New name (quote names containing spaces)")
    rename_target = p_rename.add_mutually_exclusive_group(required=True)
    rename_target.add_argument("--link", action=_SingleTarget, type=_value_type(download_id), metavar="ID", help="One download link ID")
    rename_target.add_argument("--package", action=_SingleTarget, type=_value_type(download_id), metavar="ID", help="One package ID")
    grabber_option(p_rename)

    p_directory = command("directory", "Change download destination for packages using a path on the JDownloader machine; JD may move existing files.", allow_abbrev=False)
    p_directory.add_argument("path", type=_value_type(directory_value), metavar="PATH", help="Absolute POSIX or Windows path; passed unchanged to JDownloader")
    p_directory.add_argument("--package", action="append", type=_value_type(download_id), required=True, metavar="ID", help="Package ID; repeat for multiple packages")
    grabber_option(p_directory)


def _validate_move_completed(args, error):
    has_inc = args.incomplete is not None
    has_comp = args.completed is not None
    has_modifiers = (args.keep_default or args.keep_cleanup or args.include_archives
                     or args.after_extraction)
    if args.disable and (has_inc or has_comp or has_modifiers):
        error("--disable cannot be combined with --incomplete, --completed, --keep-default, --keep-cleanup, --include-archives, or --after-extraction")
    if has_inc != has_comp:
        error("--incomplete and --completed must be specified together")
    if has_modifiers and not (has_inc and has_comp):
        error("--keep-default, --keep-cleanup, --include-archives, and --after-extraction require --incomplete and --completed")
    if args.include_archives and args.after_extraction:
        error("--include-archives and --after-extraction cannot be combined")
    if has_inc and has_comp:
        try:
            validate_directory_pair(args.incomplete, args.completed)
        except ValueError as invalid:
            error(str(invalid))


def _validate_extensions(args, error):
    if args.restart and args.action != "install":
        error("--restart is only valid with install")
    if args.yes and not args.restart:
        error("--yes is only valid with --restart")
    if args.restart and not args.yes:
        error("--restart interrupts running downloads; pass --yes to confirm")


def _define_setup_commands(command):
    p_move_completed = command(
        "move-completed",
        "Inspect or configure JDownloader to move finished packages from an incomplete directory to a completed directory via Event Scripter.",
        allow_abbrev=False, validate=_validate_move_completed)
    p_move_completed.add_argument("--incomplete", type=_value_type(directory_value), metavar="PATH", help="Absolute POSIX or Windows path for incomplete packages on the JDownloader machine")
    p_move_completed.add_argument("--completed", type=_value_type(directory_value), metavar="PATH", help="Absolute POSIX or Windows path where finished packages are moved")
    p_move_completed.add_argument("--disable", action="store_true", help="Remove the JDSH-managed move-completed Event Scripter rule")
    p_move_completed.add_argument("--keep-default", action="store_true", help="Do not update JDownloader DefaultDownloadFolder to --incomplete")
    p_move_completed.add_argument("--keep-cleanup", action="store_true", help="Do not set JDownloader CleanupAfterDownloadAction to NEVER")
    p_move_completed.add_argument("--include-archives", action="store_true", help="Also move finished packages containing archives (may conflict with auto-extraction)")
    p_move_completed.add_argument("--after-extraction", action="store_true", help="Also move archive packages: extracted files after each extraction, downloads once all are extracted")
    p_move_completed.add_argument("--json", action="store_true", dest="as_json", help="Print configuration status or result as JSON")

    p_extensions = command(
        "extensions",
        "Check or request installation of a JDownloader extension (for example eventscripter).",
        allow_abbrev=False, validate=_validate_extensions)
    p_extensions.add_argument("action", choices=("status", "install", "enable", "disable"), help="status: report install/enabled state; install: request installation; enable/disable: turn an installed extension on or off")
    p_extensions.add_argument("id", type=_value_type(extension_id), metavar="ID", help="Exact extension ID, for example eventscripter (JDownloader accepts unknown IDs, so check typos)")
    p_extensions.add_argument("--restart", action="store_true", help="With install: restart JDownloader to apply the install now (interrupts running downloads; requires --yes)")
    p_extensions.add_argument("--yes", action="store_true", help="Acknowledge that --restart interrupts running downloads")
    p_extensions.add_argument("--json", action="store_true", dest="as_json", help="Print the result as JSON")

    p_rep = command("replace", 'Replace a link: remove the original only after the new URL is online and queued.')
    p_rep.add_argument("uuid", type=_value_type(download_id), metavar="ID", help="Original download link ID shown by jd ls")
    p_rep.add_argument("url", metavar="URL", help="Replacement URL")


_COMMAND_GROUPS = (
    _define_inspection_commands,
    _define_grabber_commands,
    _define_controller_commands,
    _define_add_command,
    _define_selection_commands,
    _define_setup_commands,
    _define_monitoring_commands,
)


def _build_parser_with_commands():
    """Return the parser and the subparser for each command name and alias."""
    parser = argparse.ArgumentParser(prog="jd", add_help=False)
    # The CLI handles no-command help and no-argument TUI startup separately.
    sub = parser.add_subparsers(dest="command", required=False)

    commands = {}

    def command(name, description, *, validate=None, **kwargs):
        target = sub.add_parser(name, description=description, help=description, **kwargs)
        if validate is not None:
            # Stored on the subparser so parse_args can run it after parsing.
            target.validate = validate
        commands[name] = target
        for alias in kwargs.get("aliases", ()):
            commands[alias] = target
        return target

    for define in _COMMAND_GROUPS:
        define(command)
    return parser, commands


def _hoist_options(rest, *, value_options, accepts_value, is_flag):
    """Return ``rest`` with options before positionals, or None to leave argv as is.

    None means an option is missing its value, which argparse should report.
    A standalone -- ends option processing.
    """
    options, positionals = [], []
    index = 0
    while index < len(rest):
        arg = rest[index]
        if arg == "--":
            positionals.extend(rest[index:])
            break
        if arg in value_options:
            if index + 1 >= len(rest) or not accepts_value(rest[index + 1]):
                return None
            options.extend(rest[index:index + 2])
            index += 2
            continue
        # Positionals only preserve token order. Help/unknown options remain
        # options for argparse; they are not consumed as IDs here.
        (options if is_flag(arg) else positionals).append(arg)
        index += 1
    return options + positionals


def _is_package_id_token(value):
    # Let negative decimal IDs reach the validator; preserve real option tokens
    # so argparse can report a missing value.
    return not value.startswith("-") or (value[1:].isascii() and value[1:].isdecimal())


def _is_file_value_token(value):
    return value == "-" or not value.startswith("-")


def _normalize_argv(argv):
    """Move supported input/selection options before positionals, preserving --.

    For hyphen-prefixed file names use --file=-name.txt or ./-name.txt.
    A standalone -- terminates options; it cannot escape a file option value.
    """
    argv = list(argv)
    name = argv[0] if argv else None
    if name in (*SELECTION_OPTION_COMMANDS, "confirm"):
        flags = {"reset": ("--yes",), "confirm": ("--all",), "enable": ("--grabber",),
                 "disable": ("--grabber",), "priority": ("--grabber",)}.get(name, ())
        hoisted = _hoist_options(
            argv[1:], value_options=("--package",), accepts_value=_is_package_id_token,
            is_flag=lambda arg: arg in flags or arg.startswith("--package="),
        )
    elif name == "add":
        hoisted = _hoist_options(
            argv[1:], value_options=("-f", "--file"), accepts_value=_is_file_value_token,
            is_flag=lambda arg: arg == "--clipboard" or arg.startswith(("--file=", "-f")),
        )
    else:
        return argv
    return argv if hoisted is None else [name, *hoisted]


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse CLI arguments and validate command-specific combinations.

    This performs no configuration loading, input reading or API operations.
    Invalid arguments retain argparse stderr output and SystemExit(2). The
    CLI entry point handles global help and no-argument TUI startup separately.
    """
    parser, commands = _build_parser_with_commands()
    args = parser.parse_args(_normalize_argv(argv))
    target = commands.get(args.command)
    validate = getattr(target, "validate", None)
    if validate is not None:
        validate(args, target.error)
    return args
