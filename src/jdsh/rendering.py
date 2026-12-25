"""Rich presentation of download data; does not call JDownloader."""

import json

from rich import box
from rich.console import Console
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import config, utils
from .stats import partition_links, summarize_transfers, transfer_progress
from .diagnostics import availability_label, diagnose_link, format_availability_status

# Presentation order only; API request fields are defined in client.py.
LINK_DETAIL_FIELDS = (
    "uuid",
    "name",
    "packageUUID",
    "status",
    "advancedStatus",
    "running",
    "enabled",
    "finished",
    "skipped",
    "extractionStatus",
    "priority",
    "eta",
    "speed",
    "host",
    "bytesLoaded",
    "bytesTotal",
    "addedDate",
    "finishedDate",
    "comment",
    "url",
)

PACKAGE_DETAIL_FIELDS = (
    "uuid",
    "name",
    "status",
    "running",
    "enabled",
    "finished",
    "priority",
    "eta",
    "speed",
    "bytesLoaded",
    "bytesTotal",
    "saveTo",
    "childCount",
    "hosts",
    "comment",
)


def print_help(*, console=None):
    console = Console() if console is None else console

    # Header
    title = Text.assemble(
        ("JDSH ", "bold magenta"),
        (f"v{config.VERSION}", "dim white"),
    )

    # Syntax
    syntax = Text.assemble(
        ("Usage: ", "bold yellow"),
        ("jd ", "bold cyan"),
        ("[COMMAND] ", "bold green"),
        ("[ARGS]...", "dim white")
    )

    # Command Table
    table = Table(box=None, padding=(0, 2), show_header=False)
    # No fixed widths: a narrow width truncates command names and arguments.
    table.add_column("Command", style="bold cyan", overflow="fold")
    table.add_column("Args", style="cyan", overflow="fold")
    table.add_column("Description", style="white", overflow="fold")

    def add_cmd(name, args, desc):
        table.add_row(Text(name), Text(args), Text(desc))
    def add_section(name):
        table.add_row(Text(f"\n{name}", style="bold yellow"))

    add_section("Dashboard")
    add_cmd("jd", "", "Launch the Interactive TUI")
    add_cmd("status", "[--json]", "Show a static snapshot of the queue")

    add_section("Queue Management")
    add_cmd("list (ls)", "[-d] [--packages] [--json] [filters/sort]", "List downloads; use jd ls --help for search, filters, and sorting")
    add_cmd("show", "<id> [--json]", "Show raw link, package, URL, and diagnosis details")
    add_cmd("why", "<id> [--json]", "Explain why a download is not progressing")
    add_cmd("check", "<id> [--force] | --all [--json]", "Refresh availability; --force resumes and forces an eligible link")
    add_cmd("grabber", "[-d] [--json] [filters]", "Inspect LinkGrabber; use jd grabber --help for name, host, package, and job filters")
    add_cmd("add", "[<url>...] [--clipboard] [-f <path>]", "Add links to LinkGrabber (file: one URL per line)")
    add_cmd("confirm", "[<id>...] [--package <id>] | --all", "Move selected Grabber links/packages, or --all pending packages")
    add_cmd("remove (rm)", "[<id>...] [--package <id>]", "Remove selected links/packages from the queue")
    add_cmd("move", "[<id>...] --to <pkg> | --package <id> [--after <id>] [--grabber]", "Reorder links or packages (default: to the top)")

    add_section("Controls")
    add_cmd("enable / disable", "[<id>...] [--package <id>] [--grabber]", "Enable/disable selected links or packages")
    add_cmd("unskip", "[<id>...] [--package <id>]", "Clear the skipped state")
    add_cmd("stopmark", "[<id> | --clear] [--json]", "Show, set or clear the stop mark")
    add_cmd("resume", "[<id>...] [--package <id>]", "Request resume for selected links or packages")
    add_cmd("force", "[<id>...] [--package <id>]", "Request forced download for selected links or packages")
    add_cmd("reset", "[<id>...] [--package <id>] --yes", "Reset selected downloads (can delete files and discard progress)")
    add_cmd("priority", "<level> [<id>...] [--package <id>] [--grabber]", "Set selected link/package priorities")
    add_cmd("rename", "<name> --link <id> | --package <id> [--grabber]", "Rename one link or package")
    add_cmd("directory", "<path> --package <id> [--grabber]", "Change package download destination")
    add_cmd("extensions", "status|install|enable|disable <id> [--restart --yes] [--json]", "Check, install, enable or disable a JDownloader extension")
    add_cmd("move-completed", "[--incomplete <dir> --completed <dir> [--after-extraction] | --disable] [--json]", "Configure automatic moving of finished packages")
    add_cmd("start", "", "Start/Resume downloads")
    add_cmd("stop", "", "Stop downloads")
    add_cmd("pause", "[on|off]", "Pause or unpause downloads (default: on)")
    add_cmd("clear", "", "Remove finished items from list")
    add_cmd("accounts", "[--json] | --refresh/--enable/--disable <id>...", "Inspect or manage hoster accounts")
    add_cmd("replace", "<uuid> <url>", "Replace a dead link URL")

    add_section("Monitoring")
    add_cmd("limit", "[<speed>|off] [--json]", "Show or set the download speed limit")
    add_cmd("extraction", "[start <id>... [--package <id>] | cancel <id>] [--json]", "List, start or cancel extraction")
    add_cmd("connections", "[--max <n>] [--per-host <n>|off] [--chunks <n>] [--json]", "Show or set simultaneous downloads and chunks")
    add_cmd("captcha", "[list|save|solve|skip] [<id>] [<value>]", "Handle pending captchas; see jd captcha --help")

    add_section("Utils")
    add_cmd("doctor", "[--json]", "Diagnose configuration and JDownloader connectivity")
    add_cmd("version", "", "Show shell and core versions")
    add_cmd("help", "", "Show this help message")

    add_section("Global options")
    add_cmd("--config", "<path> [COMMAND]", "Read settings from this file (or set JDSH_CONFIG)")
    add_cmd("--version (-V)", "", "Show the shell version without connecting")

    examples = Text.from_markup(
        "[dim]# command options:[/]\n"
        "[bold cyan]jd add --help[/]\n\n"
        "[dim]# inspect queue state:[/]\n"
        "[bold cyan]jd ls[/]\n"
        "[bold cyan]jd why[/] [green]123456789[/]\n"
        "[bold cyan]jd show[/] [green]123456789[/]\n\n"
        "[dim]# force-refresh availability:[/]\n"
        "[bold cyan]jd check[/] [green]123456789[/] [green]--force[/]\n"
        "[bold cyan]jd check --all[/]"
    )

    body = Padding(table, (0, 1))

    console.print()
    console.print(Panel(
        body,
        title=title,
        border_style="#333333",
        box=box.ROUNDED,
        title_align="left"
    ))
    console.print(Padding(syntax, (1, 2)))
    console.print(Padding(examples, (0, 2)))
    console.print()


def _format_json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def render_json(payload):
    print(_format_json(payload))


def _safe_text(value, *, keep_newlines=True):
    return Text(utils.sanitize_terminal_text(value, keep_newlines=keep_newlines))


def _render_key_value_table(rows, *, console=None):
    console = Console() if console is None else console
    table = Table(box=None, show_header=False, padding=(0, 1))
    table.add_column("Field", style="bold")
    table.add_column("Value")
    for field, value in rows:
        table.add_row(field, _safe_text(value, keep_newlines=False))
    console.print(table)


def _raw_value(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return utils.sanitize_terminal_text(value)


def _raw_size(value):
    if value is None:
        return "null"
    return utils.human_size(value)


def _raw_detail_text(data, preferred_fields=LINK_DETAIL_FIELDS):
    if data is None:
        return Text("null")

    fields = [field for field in preferred_fields if field in data]
    fields.extend(sorted(field for field in data if field not in preferred_fields))

    detail = Text()
    for index, field in enumerate(fields):
        value = data.get(field)
        detail.append(f"{utils.sanitize_terminal_text(field)}:", style="bold")
        if isinstance(value, (dict, list)):
            detail.append("\n")
            detail.append(utils.sanitize_terminal_text(_format_json(value)))
        else:
            detail.append(" ")
            detail.append(_raw_value(value))
        if index < len(fields) - 1:
            detail.append("\n")
    return detail


def _yes_no(value):
    """Only real booleans are YES/NO; anything else was not reported."""
    return "YES" if value is True else "NO" if value is False else "UNKNOWN"


def _diagnosis_text(diagnosis):
    text = Text()
    text.append("state: ", style="bold")
    text.append(utils.sanitize_terminal_text(diagnosis.get("state", "UNKNOWN")))
    text.append("\nreason: ", style="bold")
    text.append(utils.sanitize_terminal_text(diagnosis.get("reason", "")))
    text.append("\nsource: ", style="bold")
    text.append(utils.sanitize_terminal_text(diagnosis.get("source", "unknown")))
    evidence = diagnosis.get("evidence")
    if evidence:
        text.append("\nevidence:\n", style="bold")
        text.append(utils.sanitize_terminal_text(_format_json(evidence)))
    return text


def render_show(payload, link_id, *, console=None):
    console = Console() if console is None else console
    console.print(Panel(
        _raw_detail_text(payload["link"]),
        title=_safe_text(f"Link: {payload['link'].get('name') or link_id}", keep_newlines=False),
        border_style="dim white",
        expand=False,
    ))

    console.print(Panel(
        _diagnosis_text(payload["diagnosis"]),
        title="Diagnosis",
        border_style="yellow",
        expand=False,
    ))

    console.print(Panel(
        _raw_detail_text(payload["package"], PACKAGE_DETAIL_FIELDS),
        title="Package",
        border_style="dim white",
        expand=False,
    ))

    console.print(Panel(
        _safe_text(_format_json(payload["downloadUrls"])),
        title="Download URLs",
        border_style="dim white",
        expand=False,
    ))


def render_why(payload, *, console=None):
    diagnosis = payload["diagnosis"]
    console = Console() if console is None else console
    _render_key_value_table(
        (
            ("ID", payload["uuid"]),
            ("Name", payload.get("name") or "null"),
            ("State", diagnosis["state"]),
            ("Availability", availability_label({"advancedStatus": payload.get("advancedStatus")})),
            ("Reason", diagnosis["reason"]),
            ("Source", diagnosis["source"]),
            ("Controller", "UNKNOWN" if payload.get("controllerState") is None else payload["controllerState"]),
        ),
        console=console,
    )

    if diagnosis["source"] == "unknown":
        console.print(
            "[dim]JDownloader did not expose a link-level reason; "
            "the raw evidence remains available via 'jd show <id>'.[/]"
        )


def render_check(payload, *, console=None):
    availability = format_availability_status(payload.get("availableStatus"))
    rows = [
        ("ID", payload.get("uuid")),
        ("Name", payload.get("name") or "null"),
        ("Availability", availability),
    ]
    force = payload.get("force")
    if force is not None:
        if force["requested"]:
            outcome = "requested"
        else:
            reason = force.get("skippedReason")
            outcome = f"not applied: {reason}" if reason else "failed"
        rows.append(("Force download", outcome))
    _render_key_value_table(rows, console=console)


def render_list(links, detail=False, *, filtered=False, console=None):
    console = Console() if console is None else console
    if not links:
        render_message("No downloads match the filters." if filtered else "Download queue is empty.", console=console)
        return
    if detail:
        for link in links:
            panel = Panel(
                _raw_detail_text(link),
                title=_safe_text(link['name'], keep_newlines=False),
                border_style="dim white",
                expand=False
            )
            console.print(panel)
    else:
        table = Table(box=box.SIMPLE_HEAD)
        table.add_column("ID", style="dim", no_wrap=True)
        table.add_column("State")
        table.add_column("Availability")
        table.add_column("Done/Total", justify="right")
        table.add_column("Host")
        table.add_column("Finished at", no_wrap=True)
        table.add_column("Reason")
        table.add_column("Name")

        for link in links:
            diagnosis = diagnose_link(link)
            size_fmt = f"{_raw_size(link.get('bytesLoaded'))}/{_raw_size(link.get('bytesTotal'))}"

            table.add_row(
                _safe_text(link['uuid'], keep_newlines=False),
                _safe_text(diagnosis["state"], keep_newlines=False),
                _safe_text(availability_label(link), keep_newlines=False),
                size_fmt,
                _safe_text(_raw_value(link.get("host")), keep_newlines=False),
                utils.human_timestamp(link.get("finishedDate")),
                _safe_text(diagnosis["reason"], keep_newlines=False),
                _safe_text(link['name'], keep_newlines=False),
            )
        console.print(table)


def render_packages(packages, *, filtered=False, console=None):
    console = Console() if console is None else console
    if not packages:
        render_message("No downloads match the filters." if filtered else "Download queue is empty.", console=console)
        return
    table = Table(title="Packages (sizes and states describe matched links)", box=box.SIMPLE_HEAD)
    for name in ("Package ID", "Name", "Links matched/total", "Done/Total",
                 "States", "Hosts", "Finished at"):
        table.add_column(name, no_wrap=name in ("Package ID", "Finished at"))
    for package in packages:
        states = ", ".join(f"{state}: {count}" for state, count in sorted(package["states"].items()))
        table.add_row(
            _safe_text(package["uuid"] if package["uuid"] is not None else "UNKNOWN", keep_newlines=False),
            _safe_text(package["name"] if package["name"] is not None else "Unknown package name", keep_newlines=False),
            f"{package['matchedCount']}/{package['linkCount']}",
            f"{_raw_size(package['bytesLoaded'])}/{_raw_size(package['bytesTotal'])}",
            _safe_text(states, keep_newlines=False),
            _safe_text(", ".join(package["hosts"]) or "UNKNOWN", keep_newlines=False),
            utils.human_timestamp(package.get("finishedDate")),
        )
    console.print(table)


def render_grabber(links, detail=False, *, filtered=False, console=None):
    console = Console() if console is None else console
    if not links:
        render_message("No LinkGrabber links match the filters." if filtered else "LinkGrabber is empty.", console=console)
        return
    table = Table(title=f"Pending Links ({len(links)})", box=box.SIMPLE)
    for label in ("ID", "Package ID", "Enabled", "Availability", "Host", "Name"):
        table.add_column(label)
    for link in links:
        row = [_safe_text(link.get("uuid", "UNKNOWN"), keep_newlines=False),
               _safe_text(link.get("packageUUID", "UNKNOWN"), keep_newlines=False),
               _yes_no(link.get("enabled")),
               _safe_text(link.get("availability") or "NOT REPORTED", keep_newlines=False),
               _safe_text(link.get("host") or "UNKNOWN", keep_newlines=False),
               _safe_text(link.get("name") or "", keep_newlines=False)]
        table.add_row(*row)
    console.print(table)
    if detail:
        for link in links:
            console.print(Panel(
                _safe_text(_format_json(link)),
                title=_safe_text(f"LinkGrabber link {link.get('uuid', 'UNKNOWN')}", keep_newlines=False),
            ))
    render_message("Use 'jd confirm ID' or 'jd confirm --package ID' to move specific Grabber entries, "
                   "or 'jd confirm --all' to move ALL pending packages regardless of listing filters. "
                   "Use 'jd start' to start or resume the controller; JD auto-start settings may also apply.", console=console)


def render_status(state, links, *, console=None):
    active, _ = partition_links(links)
    summary = summarize_transfers(active)

    console = Console() if console is None else console
    console.print(Text.assemble(("State:", "bold"), "  ", utils.sanitize_terminal_text(state, keep_newlines=False)))
    console.print(f"[bold]Speed:[/bold]  {utils.human_size(summary.speed)}/s")
    console.print(f"[bold]Active:[/bold] {len(active)}")

    if active:
        table = Table(box=box.SIMPLE_HEAD, show_edge=False)
        table.add_column("Name")
        table.add_column("%", justify="right")
        table.add_column("Size", justify="right")
        table.add_column("Speed", justify="right", style="cyan")
        table.add_column("ETA", justify="right", style="green")

        for link in active:
            progress = transfer_progress(link)
            size_str = f"{utils.human_size(progress.loaded)}/{utils.human_size(progress.total)}"

            table.add_row(
                _safe_text(link['name'], keep_newlines=False),
                utils.human_percent(progress.percent, precision=1),
                size_str,
                f"{utils.human_size(progress.speed)}/s",
                utils.human_eta(progress.eta)
            )
        console.print(table)


def render_check_all(payload, *, console=None):
    console = Console() if console is None else console
    if payload["started"]:
        render_message(
            f"Started online status check for {payload['linkCount']} links. "
            "JDownloader will process them in the background.", console=console,
        )
    else:
        render_message("No download links to check.", console=console)


def render_accounts(accounts, *, console=None):
    console = Console() if console is None else console
    if not accounts:
        render_message("No hoster accounts configured.", console=console)
        return
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Hoster")
    table.add_column("Enabled")
    table.add_column("Valid")
    table.add_column("Traffic Left", justify="right")
    table.add_column("Valid Until", no_wrap=True)
    table.add_column("Error")
    for account in accounts:
        traffic_left = account.get("trafficLeft")
        if traffic_left == -1:
            traffic_str = "Unlimited"
        elif isinstance(traffic_left, (int, float)) and not isinstance(traffic_left, bool) and traffic_left >= 0:
            traffic_str = utils.human_size(traffic_left)
        else:
            traffic_str = "-"
        valid_until = account.get("validUntil")
        valid_until_str = "-" if valid_until in (None, -1, 0) else utils.human_timestamp(valid_until)
        error_text = account.get("errorString") or account.get("errorType") or account.get("error") or "-"
        account_uuid = account.get("uuid")
        table.add_row(
            _safe_text("UNKNOWN" if account_uuid is None else account_uuid, keep_newlines=False),
            _safe_text(account.get("hostname") or "UNKNOWN", keep_newlines=False),
            _yes_no(account.get("enabled")),
            _yes_no(account.get("valid")),
            traffic_str,
            valid_until_str,
            _safe_text(error_text, keep_newlines=False),
        )
    console.print(table)


def render_doctor(report, *, console=None):
    rows = [
        ("Status", "OK" if report.get("ok") else "FAILED"),
        ("Version", f"JDSH v{report.get('version', '0.0.0')}"),
    ]
    config_source = report.get("configSource")
    config_path = report.get("configPath")
    if config_source == "file":
        rows.append(("Config", config_path or "file"))
    elif config_source == "default":
        rows.append(("Config", "defaults (no jdsh.conf / jdsh.config found)"))
    else:
        rows.append(("Config", f"ERROR: {report.get('configError') or 'invalid configuration'}"))

    settings = report.get("settings")
    if isinstance(settings, dict):
        host = str(settings.get("host", ""))
        port = settings.get("port")
        formatted_host = f"[{host}]" if ":" in host and not (host.startswith("[") and host.endswith("]")) else host
        rows.append(("Endpoint", f"{formatted_host}:{port}"))
        rows.append(("Loopback", "yes" if settings.get("isLoopback") else "no"))
        rows.append(("Insecure Remote", "allowed" if settings.get("allowInsecureRemote") else "blocked"))
        rows.append(("Refresh Rate", f"{settings.get('refreshRate')}s"))
        rows.append(("Timeout", f"{settings.get('timeout')}s"))

    if report.get("connected"):
        rows.append(("Connection", "OK"))
        core_rev = report.get("coreRevision")
        rows.append(("JD Core", "UNKNOWN" if core_rev is None else core_rev))
        ctrl = report.get("controllerState")
        rows.append(("Controller", "UNKNOWN" if ctrl is None else ctrl))
    elif config_source == "error":
        rows.append(("Connection", "SKIPPED (fix configuration first)"))
    else:
        rows.append(("Connection", f"FAILED: {report.get('connectionError') or 'unknown error'}"))

    _render_key_value_table(rows, console=console)


def render_extension(payload, *, console=None):
    action = payload.get("action")
    rows = [("Extension", payload.get("id", "-"))]
    if action == "already-installed":
        rows.append(("Status", "INSTALLED (nothing to do)"))
    elif action == "requested":
        rows.append(("Status", "INSTALL REQUESTED (not installed yet)"))
        ext_id = payload.get("id", "<id>")
        rows.append(("Next", f"Apply it with 'jd extensions install {ext_id} --restart --yes' or restart JDownloader, then run 'jd extensions status {ext_id}'"))
    elif action == "restarting":
        rows.append(("Status", "INSTALL REQUESTED (JDownloader is restarting to apply it)"))
        rows.append(("Next", f"Wait a few minutes, then run 'jd extensions status {payload.get('id', '<id>')}'"))
    elif action == "pending":
        want = "DISABLED" if payload.get("enabled") else "ENABLED"
        rows.append(("Status", f"{want} REQUESTED (not applied yet)"))
        ext_id = payload.get("id", "<id>")
        rows.append(("Next", f"Restart JDownloader, then run 'jd extensions status {ext_id}'"))
    elif action in ("enabled", "disabled", "unchanged"):
        state = "ENABLED" if payload.get("enabled") else "DISABLED"
        rows.append(("Status", f"{state} (nothing to do)" if action == "unchanged" else state))
        if action == "enabled":
            rows.append(("Note", "Restart JDownloader if the extension does not run yet"))
    else:
        rows.append(("Status", "INSTALLED" if payload.get("installed") else "NOT INSTALLED"))
        if payload.get("installed") and "enabled" in payload:
            enabled = payload["enabled"]
            rows.append(("Enabled", "unknown" if enabled is None else ("yes" if enabled else "no")))
    _render_key_value_table(rows, console=console)


def render_move_completed(payload, *, console=None):
    action = payload.get("action")
    if action == "disabled":
        removed = payload.get("removedScripts", 0)
        status = f"DISABLED (removed {removed} managed script{'s' if removed != 1 else ''})"
    elif payload.get("configured"):
        status = "CONFIGURED"
    elif payload.get("inactiveReason"):
        status = f"INACTIVE ({payload['inactiveReason']})"
    else:
        status = "NOT CONFIGURED"

    rows = [("Status", status)]
    if payload.get("incompleteDirectory") is not None:
        rows.append(("Incomplete Dir", payload["incompleteDirectory"]))
    if payload.get("completedDirectory") is not None:
        rows.append(("Completed Dir", payload["completedDirectory"]))
    if payload.get("configured") or payload.get("inactiveReason"):
        rows.append(("Include Archives", "yes" if payload.get("includeArchives") else "no"))
        rows.append(("After Extraction", "yes" if payload.get("afterExtraction") else "no"))
    if "defaultDownloadFolder" in payload:
        rows.append(("Default Folder", payload.get("defaultDownloadFolder") or "-"))
    if "cleanupAfterDownload" in payload:
        rows.append(("Cleanup Action", payload.get("cleanupAfterDownload") or "-"))

    installed = payload.get("eventScripterInstalled")
    enabled = payload.get("eventScripterEnabled")
    if installed is False:
        es_status = "NOT INSTALLED"
    elif enabled is True:
        es_status = "ENABLED"
    elif enabled is False:
        es_status = "DISABLED"
    else:
        es_status = "INSTALLED" if installed else "UNKNOWN"
    rows.append(("Event Scripter", es_status))
    if installed and enabled is None:
        rows.append(("Warning", "Event Scripter enabled state is unknown; run 'jd extensions status eventscripter'"))

    if payload.get("scriptName") and action != "disabled":
        rows.append(("Managed Script", payload["scriptName"]))
    if payload.get("restartRecommended"):
        rows.append(("Note", "Event Scripter was enabled; restart JDownloader if the extension was not loaded"))
    if action == "disabled":
        rows.append(("Note", "DefaultDownloadFolder and CleanupAfterDownloadAction were left unchanged"))

    _render_key_value_table(rows, console=console)


def render_speed_limit(payload, *, console=None):
    limit = payload["bytesPerSecond"]
    stored = "unknown" if limit is None else f"{utils.human_size(limit)}/s"
    render_message(f"Speed limit: {stored}" if payload["enabled"] else f"Speed limit: off (stored: {stored})",
                   console=console)
    if payload["paused"]:
        render_message("Downloads are paused: this is the temporary pause speed, not your limit.",
                       console=console)


def _render_records(records, columns, empty, *, console=None):
    console = Console() if console is None else console
    if not records:
        render_message(empty, console=console)
        return
    table = Table(box=box.SIMPLE)
    for heading, _ in columns:
        table.add_column(heading, overflow="fold")
    for record in records:
        table.add_row(*(_safe_text("-" if record.get(key) is None else record[key], keep_newlines=False)
                        for _, key in columns))
    console.print(table)


def render_extraction(jobs, *, console=None):
    _render_records(jobs, (("Controller ID", "controllerId"), ("Status", "controllerStatus"),
                           ("Type", "type"), ("Archive", "archiveName")),
                    "No archives are being extracted or queued.", console=console)


def render_stop_mark(payload, *, console=None):
    link = payload.get("link")
    if payload["state"] != "set":
        text = "No stop mark." if payload["state"] == "none" else "A stop mark is set (not on a listed link)."
        render_message(text, console=console)
        return
    rows = [("Stop mark", "set")]
    if link is not None:
        rows += [("ID", link.get("uuid")), ("Name", link.get("name") or "null")]
    _render_key_value_table(rows, console=console)


def render_connections(payload, *, console=None):
    per_host = payload.get("maxPerHost") if payload.get("perHostEnabled") else "off"
    _render_key_value_table(
        (("Simultaneous downloads", payload.get("maxDownloads")),
         ("Per host", per_host),
         ("Connections per file", payload.get("chunksPerFile"))),
        console=console,
    )


def render_captchas(jobs, *, console=None):
    _render_records(jobs, (("ID", "id"), ("Host", "hoster"), ("Type", "type"),
                           ("Link ID", "link"), ("Explanation", "explain")),
                    "No captchas are listed as pending.", console=console)


def render_message(message, *, console=None):
    """Write literal command feedback to the selected presentation output."""
    console = Console() if console is None else console
    console.print(_safe_text(message))
