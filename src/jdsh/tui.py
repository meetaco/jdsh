import time
import sys
import os
import codecs
from collections import deque
from typing import Any

from rich.live import Live
from rich.table import Table
from rich.layout import Layout
from rich.panel import Panel
from rich.console import Console
from rich.align import Align
from rich.progress_bar import ProgressBar
from rich.text import Text
from rich import box

from . import tui_runtime, utils
from .errors import ServiceError
from .stats import summarize_transfers, transfer_progress
from .tui_actions import describe_action, describe_marked_action, execute_action
from .tui_details import Details
from .tui_marks import Marks
from .tui_navigation import KeyDecoder, Navigation, WINDOWS_KEYS
from .tui_search import Search
from .tui_runtime import run_loop

msvcrt: Any = None
select: Any
tty: Any
termios: Any

try:
    # Linux & MacOS
    import select
    import tty
    import termios
except ImportError:
    # Windows
    select = tty = termios = None
    import msvcrt

MIN_TERMINAL_ROWS = 18
HEADER_FOOTER_ROWS = 6
# Two panel borders, header, separator, and SIMPLE table trailing blank row.
PANEL_CHROME_ROWS = 5


class KeyboardInput:
    def __init__(self):
        self.decoder = KeyDecoder()
        self.pending = deque()
        self.windows_prefix = False
        self.utf8 = codecs.getincrementaldecoder('utf-8')(errors='ignore')
        self.windows_surrogate = None

    def __enter__(self):
        self.pending.clear()
        self.decoder.reset()
        self.utf8.reset()
        self.windows_prefix = False
        self.windows_surrogate = None
        if termios:
            self.old_settings = termios.tcgetattr(sys.stdin)
            tty.setcbreak(sys.stdin.fileno())
        return self

    def __exit__(self, type, value, traceback):
        try:
            if termios:
                termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self.old_settings)
        finally:
            self.utf8.reset()
            self.decoder.reset()
            self.pending.clear()
            self.windows_prefix = False
            self.windows_surrogate = None

    def _next_key(self):
        key = self.pending.popleft()
        if key == "\x03":
            raise KeyboardInterrupt
        return key

    def get_key(self):
        if self.pending:
            return self._next_key()
        self.pending.extend(self.decoder.expire())
        if self.pending:
            return self._next_key()
        if termios:
            try:
                readable = select.select([sys.stdin], [], [], 0)[0]
                chunk = os.read(sys.stdin.fileno(), 64) if readable else None
            except (OSError, ValueError) as error:
                raise ServiceError("Terminal input is unavailable") from error
            if chunk == b"":
                raise ServiceError("Terminal input closed")
            if chunk is not None:
                # Read bytes directly: TextIO buffering can hide the rest of an
                # escape sequence from select(). Navigation keys are ASCII.
                self.pending.extend(self.decoder.feed(self.utf8.decode(chunk)))
        elif msvcrt is not None and msvcrt.kbhit():
            key = msvcrt.getwch()
            if self.windows_surrogate is not None:
                high = self.windows_surrogate
                self.windows_surrogate = None
                if 0xDC00 <= ord(key) <= 0xDFFF:
                    key = chr(0x10000 + ((ord(high) - 0xD800) << 10) + ord(key) - 0xDC00)
            if not self.windows_prefix and 0xD800 <= ord(key) <= 0xDBFF:
                self.windows_surrogate = key
                return None
            if self.windows_prefix:
                self.windows_prefix = False
                decoded = WINDOWS_KEYS.get(key)
                if decoded:
                    self.pending.append(decoded)
                # Unknown extended keys are discarded, never replayed as commands.
            # getwch uses U+00E0 for an extended-key prefix, also the glyph à.
            # This console API cannot disambiguate those representations.
            elif key in ("\x00", "\xe0"):
                self.windows_prefix = True
            else:
                self.pending.extend(self.decoder.feed(key))
        return self._next_key() if self.pending else None


def _header_panel(grid, border_color, health=None, health_style=None):
    return Panel(grid, title="JDownloader Panel",
                 subtitle=Text(health, style=health_style, no_wrap=True, overflow="ellipsis") if health else None,
                 border_style=border_color, box=box.ROUNDED)


class RefreshHeader:
    """Render age on Rich's refresh thread even while the input thread is polling.

    Only read the captured snapshot/clock. Row selection and API calls remain on
    the input thread; no shared Navigation or Layout is mutated here.
    """

    def __init__(self, grid, border_color, snapshot, clock):
        self.grid, self.border_color = grid, border_color
        self.snapshot, self.clock = snapshot, clock

    def __rich_console__(self, console, options):
        health = tui_runtime.refresh_status(self.snapshot, self.clock())
        style = "green" if self.snapshot.last_success_at is not None and self.snapshot.error is None else "yellow"
        # Preserve the Layout's height when delegating; yielding a renderable
        # directly makes Rich reset height and may clip the subtitle off-screen.
        yield from console.render(_header_panel(self.grid, self.border_color, health, style), options)


def _state_styles(state, override_status):
    if override_status:
        return "bold yellow", "yellow"
    if state in ("RUNNING", "DOWNLOADING"):
        return "bold bright_green", "green"
    if state in ("STOPPED", "STOPPED_STATE", "IDLE"):
        return "bold red", "red"
    return "bold yellow", "yellow"


def _row_id(link, compact):
    value = utils.sanitize_terminal_text(link.get("uuid", "?"), keep_newlines=False)
    return Text("..." + value[-7:] if compact and len(value) > 10 else value)


def _name_cell(link, marks):
    name = " ".join(utils.sanitize_terminal_text(link["name"]).splitlines())
    return Text("* " + name if marks is not None and marks.covers(link) else name)


def _pane_title(base, shown_count, total_count, search):
    if search is None or search.query is None:
        return base
    return f"{base} ({shown_count}/{total_count} matches)"


def _build_header(state, full_running, enabled_unfinished, override_status,
                  refresh_status, refresh_snapshot, refresh_clock):
    summary = summarize_transfers(full_running)
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1)
    grid.add_column(ratio=1)
    grid.add_column(ratio=1)

    display_state = " ".join(str(override_status or state).splitlines())
    st_style, border_color = _state_styles(state, override_status)

    state_text = Text.assemble(
        "State: ",
        (utils.sanitize_terminal_text(display_state, keep_newlines=False), st_style),
    )
    state_text.no_wrap = True
    state_text.overflow = "ellipsis"
    grid.add_row(
        state_text,
        Text.assemble("Speed: ", (f"{utils.human_size(summary.speed)}/s", "bold cyan")),
        f"[dim]Running total:[/dim] {utils.human_size(summary.total)}",
    )
    grid.add_row(
        Text.assemble(
            "Running: ",
            (str(len(full_running)), "bold white"),
            "  |  Enabled unfinished: ",
            (str(len(enabled_unfinished)), "dim white"),
        ),
        f"[dim]Running done: [/dim] {utils.human_size(summary.loaded)}",
        f"[dim]Running left: [/dim] [yellow]{utils.human_size(summary.remaining)}[/]",
    )

    if refresh_snapshot is None:
        return _header_panel(grid, border_color, refresh_status)
    return RefreshHeader(
        grid, border_color, refresh_snapshot,
        time.monotonic if refresh_clock is None else refresh_clock,
    )


def _build_running_panel(running_links, full_running, navigation, compact, search, marks):
    table = Table(expand=True, box=box.SIMPLE, show_edge=False, pad_edge=False)
    table.add_column("ID", width=10 if compact else None, no_wrap=True)
    table.add_column("Name", ratio=3, no_wrap=True)
    table.add_column("Progress", ratio=2, no_wrap=True)
    table.add_column("%", width=5, justify="right", no_wrap=True)
    if not compact:
        table.add_column("Size (Done/Total)", width=20, justify="right", style="dim", no_wrap=True)
    table.add_column("Speed", width=10 if compact else 12, justify="right", style="cyan", no_wrap=True)
    if not compact:
        table.add_column("ETA", width=10, justify="right", style="green", no_wrap=True)

    if not running_links:
        empty_row = (
            ["", "[dim italic]No running links[/]", "", "", "-"]
            if compact
            else ["", "[dim italic]No running links[/]", "", "", "", "-", "-"]
        )
        table.add_row(*empty_row)
    else:
        for index, link in enumerate(navigation.visible(0), navigation.offsets[0]):
            progress = transfer_progress(link)
            bar = Text("-", justify="center") if progress.percent is None else ProgressBar(
                total=100, completed=progress.percent, width=None, style="grey23",
                complete_style="bold bright_cyan", finished_style="bold bright_green",
            )
            size_str = f"{utils.human_size(progress.loaded)}/{utils.human_size(progress.total)}"

            row = [
                _row_id(link, compact),
                _name_cell(link, marks),
                bar,
                utils.human_percent(progress.percent),
            ]
            if not compact:
                row.append(size_str)
            row.append(f"{utils.human_size(progress.speed)}/s")
            if not compact:
                row.append(utils.human_eta(progress.eta))
            table.add_row(
                *row,
                style="bold reverse" if navigation.pane == 0 and index == navigation.indices[0] else None,
            )

    title = _pane_title("Running Links", len(running_links), len(full_running), search)
    return Panel(table, title=title, border_style="cyan" if navigation.pane == 0 else "white", box=box.ROUNDED)


def _build_enabled_panel(enabled_unfinished_links, full_unfinished, navigation, compact, search, marks,
                         show_disabled):
    table = Table(expand=True, box=box.SIMPLE, show_edge=False, pad_edge=False)
    table.add_column("ID", width=10 if compact else None, no_wrap=True)
    table.add_column("Name", ratio=1, no_wrap=True)
    table.add_column("Status", ratio=1, style="yellow", no_wrap=True)
    table.add_column("Total Size", width=14 if compact else 24, justify="right", style="dim", no_wrap=True)

    if not enabled_unfinished_links:
        empty = "No unfinished links" if show_disabled else "No enabled unfinished links"
        table.add_row("", f"[dim italic]{empty}[/]", "-", "-")
    else:
        for index, link in enumerate(navigation.visible(1), navigation.offsets[1]):
            status = link.get("status")
            status = "null" if status is None else " ".join(utils.sanitize_terminal_text(status).splitlines())
            disabled = link.get("enabled") is False
            if disabled:
                reason = "" if link.get("status") is None else status.strip()
                status = f"Disabled: {reason}" if reason else "Disabled"
            selected = navigation.pane == 1 and index == navigation.indices[1]
            table.add_row(
                _row_id(link, compact),
                _name_cell(link, marks),
                Text(status),
                utils.human_size(link.get("bytesTotal")),
                style="bold reverse" if selected else "dim" if disabled else None,
            )

    base = "Unfinished Links" if show_disabled else "Enabled Unfinished Links"
    title = _pane_title(base, len(enabled_unfinished_links), len(full_unfinished), search)
    return Panel(table, title=title, border_style="cyan" if navigation.pane == 1 else "dim white", box=box.ROUNDED)


def _key_help(width):
    if width < 100:
        return "j/k Tab /Find d Info a All Spc/p Mark|e On/Off r Resume f Force c Chk|s Run ^C"
    return "j/k Tab PgUp/Dn Home/End|/ Find d Info a All Spc/p Mark|e On/Off r Resume f Force c Check|s Run ^C"


def _build_footer(navigation, width, search, marks, show_disabled):
    pane = navigation.pane
    count = len(navigation.rows[pane])
    first = navigation.offsets[pane] + 1 if count else 0
    last = min(count, navigation.offsets[pane] + navigation.capacity[pane])
    label = "Running" if pane == 0 else "Unfinished" if show_disabled else "Enabled unfinished"
    query_label = "" if search is None or search.query is None else " | /" + search.query
    mark_label = f" | Marked: {marks.label(navigation.rows[0] + navigation.rows[1])} (Esc clears)" if marks else ""
    footer_text = Text(
        f"{label}: {first}-{last}/{count} | Selected ID: {navigation.selected_id if navigation.selected_id is not None else '-'}{mark_label}{query_label}\n"
        + _key_help(width),
        no_wrap=True, overflow="ellipsis",
    )
    return Align.center(search.prompt(width) if search is not None and search.editing else footer_text)


def _listed_unfinished(links, show_disabled):
    return links if show_disabled else [link for link in links if link.get("enabled") is not False]


def generate_layout(state, running_links, enabled_unfinished_links, override_status=None,
                    *, navigation=None, height=25, width=100, refresh_status=None,
                    refresh_snapshot=None, refresh_clock=None, details=None, search=None,
                    marks=None, show_disabled=False):
    if height < MIN_TERMINAL_ROWS:
        return Panel(Text("Terminal too short: use at least 18 rows. Ctrl+C quits."), border_style="red")
    enabled_unfinished = _listed_unfinished(enabled_unfinished_links, False)
    if not show_disabled:
        enabled_unfinished_links = enabled_unfinished
    full_running, full_unfinished = running_links, enabled_unfinished_links
    if search is not None:
        running_links = search.filter(running_links)
        enabled_unfinished_links = search.filter(enabled_unfinished_links)
    # Render transient poll failures with empty panes without changing the saved selection.
    navigation = Navigation() if navigation is None or state == "ERROR" else navigation
    navigation.sync(running_links, enabled_unfinished_links)
    body_height = max(0, height - HEADER_FOOTER_ROWS)
    running_height = max(6, min(body_height - HEADER_FOOTER_ROWS, body_height * 2 // 3))
    pane_heights = (running_height, max(6, body_height - running_height))
    navigation.resize([max(1, value - PANEL_CHROME_ROWS) for value in pane_heights])

    header = _build_header(
        state, full_running, enabled_unfinished, override_status,
        refresh_status, refresh_snapshot, refresh_clock,
    )

    if details is not None and details.is_open:
        polling_failed = not refresh_snapshot.is_available if refresh_snapshot is not None else state == "ERROR"
        panel = details.panel(width, body_height, polling_failed=polling_failed)
        layout = Layout()
        layout.split(Layout(header, size=4), Layout(panel, size=body_height),
                     Layout(Align.center(details.footer()), size=2))
        return layout

    # Compact mode keeps the name/progress usable at 80 columns.
    compact = width < 100
    panel_running = _build_running_panel(running_links, full_running, navigation, compact, search, marks)
    panel_enabled = _build_enabled_panel(enabled_unfinished_links, full_unfinished, navigation, compact, search, marks,
                                         show_disabled)
    footer = _build_footer(navigation, width, search, marks, show_disabled)

    layout = Layout()
    layout.split(
        Layout(header, size=4),
        Layout(panel_running, size=pane_heights[0]),
        Layout(panel_enabled, size=pane_heights[1]),
        Layout(footer, size=2),
    )
    return layout


class _DashboardView:
    """Screen state and key handling for one run of the dashboard."""

    def __init__(self, client, console, live, clock):
        self.client = client
        self.console = console
        self.live = live
        self.clock = clock
        self.navigation = Navigation()
        self.details = Details(console)
        self.search = Search()
        self.marks = Marks()
        self.show_disabled = False
        self.last_size = None

    def render(self, snapshot, override_status, *, refresh=False):
        size = self.console.size
        self.last_size = size
        self.live.update(generate_layout(
            snapshot.state, snapshot.running_links, snapshot.enabled_unfinished_links,
            override_status=override_status, navigation=self.navigation,
            height=size.height, width=size.width,
            refresh_snapshot=snapshot, refresh_clock=self.clock,
            details=self.details, search=self.search, marks=self.marks,
            show_disabled=self.show_disabled,
        ), refresh=refresh)

    def on_idle_refresh(self, snapshot, override_status):
        if self.console.size != self.last_size:
            self.render(snapshot, override_status)

    def handle_view_key(self, key, snapshot):
        if self.search.handle_key(key):
            return True
        if key == '/' and not self.details.is_open:
            self.search.begin()
            return True
        if self.details.is_open and key == "q":
            self.details.close()
            return True
        if self.details.is_open and self.details.scroll(key):
            return True
        if self.details.is_open and key == "\t":
            return True  # Pane switching resumes after closing details.
        if key == "d":
            # Detail reads are explicit and do not run during poll errors.
            target = self.details.link_id if self.details.is_open else self.navigation.selected_id
            if snapshot.is_available and target is not None:
                self.render(snapshot, "Loading details", refresh=True)
                self.details.fetch(self.client.device, target)
            return True
        if key == "a" and not self.details.is_open:
            self.show_disabled = not self.show_disabled
            return True
        if self.details.is_open and key == "s" and snapshot.is_available:
            self.details.controller_requested = True
        return not self.details.is_open and self._handle_mark_key(key, snapshot)

    def _handle_mark_key(self, key, snapshot):
        if key == "escape" and self.marks:
            self.marks.clear()
        elif key == " " and snapshot.is_available:
            self.marks.toggle_link(self.navigation.selected_row)
        elif key == "p" and snapshot.is_available:
            self.marks.toggle_package(self.navigation.selected_row)
        else:
            return False
        return True

    def handle_action_key(self, key, snapshot, controller):
        if self.details.is_open or self.search.editing or not snapshot.is_available:
            return False
        if self.marks:
            rows = snapshot.running_links + snapshot.enabled_unfinished_links
            # A link marked by itself counts even while hidden, so "a" never flips
            # what "e" does. A marked package is judged by its listed links only.
            listed = snapshot.running_links + _listed_unfinished(
                snapshot.enabled_unfinished_links, self.show_disabled)
            action = describe_marked_action(key, [
                row for row in rows
                if row.get("uuid") in self.marks.links or (row in listed and self.marks.covers(row))
            ])
            link_ids, package_ids = self.marks.targets(rows)
        else:
            selected = self.navigation.selected_row
            target_id = self.navigation.selected_id
            if selected is None or target_id is None:
                return False
            action = describe_action(key, selected)
            link_ids, package_ids = [target_id], []
        if action is None:
            return False
        action_name, feedback = action
        # "e" picks its direction from the rows, which are stale after an action.
        if key == "e" and controller.pending_feedback is not None:
            return False
        self.render(snapshot, feedback, refresh=True)
        try:
            execute_action(self.client.device, action_name, link_ids, package_ids)
            controller.clear_operation_error()
            controller.pending_feedback = feedback
        except ServiceError as error:
            controller.set_operation_error(f"ERROR: {error}")
        return True

    def handle_navigation(self, key):
        # Detail mode never forwards keys to the hidden queue, including
        # future navigation shortcuts. Unhandled keys retain normal sleep.
        return not self.details.is_open and not self.search.editing and self.navigation.handle_key(key)


def run(client, *, console=None, keyboard=None, clock=None, sleep=None):
    console = Console() if console is None else console
    clock = time.monotonic if clock is None else clock
    sleep = time.sleep if sleep is None else sleep
    console.clear()

    try:
        keyboard = KeyboardInput() if keyboard is None else keyboard
        with keyboard as kbd, Live(console=console, refresh_per_second=4, screen=True) as live:
            view = _DashboardView(client, console, live, clock)
            run_loop(client, get_key=kbd.get_key, render=view.render, clock=clock, sleep=sleep,
                     handle_key=view.handle_navigation, on_idle=view.on_idle_refresh,
                     handle_view_key=view.handle_view_key, handle_action_key=view.handle_action_key,
                     poller=tui_runtime.make_poller(client))
    except KeyboardInterrupt:
        pass
