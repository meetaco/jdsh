"""Dashboard state and scheduling, independent of Rich and terminal input."""

import logging
import threading
from dataclasses import dataclass
from typing import List, Optional

from .client import JDClient
from .diagnostics import is_controller_active, is_controller_paused
from .errors import ServiceError


OPERATION_ERROR_SECONDS = 5.0
MIN_REFRESH_SECONDS = 0.1
INPUT_POLL_SECONDS = 0.1


@dataclass(frozen=True)
class Snapshot:
    """Retain raw list/dict references without mutating them; frozen is shallow."""

    state: str
    running_links: List[dict]
    enabled_unfinished_links: List[dict]
    error: Optional[str] = None
    last_success_at: Optional[float] = None
    consecutive_failures: int = 0

    @property
    def is_available(self):
        return self.error is None and self.state not in ("CONNECTING...", "ERROR")


def refresh_status(snapshot, now):
    """Describe poll health using monotonic elapsed time, not download state."""
    if snapshot.last_success_at is None:
        updated = "No successful refresh yet"
    else:
        age = max(0, int(now - snapshot.last_success_at))
        updated = f"Last success: {age}s ago"
    if snapshot.error is not None:
        count = snapshot.consecutive_failures
        failures = "failure" if count == 1 else "failures"
        return f"Retrying ({count} {failures}) | {updated}"
    if snapshot.last_success_at is None:
        return f"Connecting | {updated}"
    return f"Live | {updated}"


def poll_stats(client, *, fetch=None):
    try:
        state, running, unfinished = (client.fetch_stats if fetch is None else fetch)()
        return state, running, unfinished, None
    except ServiceError as e:
        logging.getLogger(__name__).debug("Polling failed", exc_info=True)
        return "ERROR", [], [], f"ERROR: {e}"


class InlinePoller:
    """Poll on the calling thread; for injected clients that are not ``JDClient``."""

    def __init__(self, client):
        self.client = client
        self._result = None

    def request(self, *, fresh=False):
        self._result = poll_stats(self.client)

    def take(self):
        result, self._result = self._result, None
        return result


class BackgroundPoller:
    """Poll on a worker thread so that slow requests never delay key handling.

    ``myjdapi`` matches responses against a request ID stored on the instance, so
    the worker needs its own connection rather than the one actions use. All
    methods are for the input thread.
    """

    def __init__(self, settings, client_factory=JDClient):
        self._settings = settings
        self._client_factory = client_factory
        self._client = None
        self._thread = None
        self._outcome = []
        self._stale = False

    def _fetch(self):
        if self._client is None:
            client = self._client_factory(self._settings)
            client.connect()
            self._client = client
        return self._client.fetch_stats()

    def _work(self, outcome):
        try:
            outcome.append((poll_stats(self, fetch=self._fetch), None))
        except BaseException as error:  # re-raised on the input thread
            outcome.append((None, error))

    def _start(self):
        self._outcome, self._stale = [], False
        self._thread = threading.Thread(target=self._work, args=(self._outcome,), daemon=True)
        self._thread.start()

    def request(self, *, fresh=False):
        """Start a poll unless one is in flight; ``fresh`` discards that one."""
        if self._thread is None:
            self._start()
        elif fresh:
            self._stale = True

    def take(self):
        """Return a finished poll result once, otherwise None."""
        if self._thread is None or self._thread.is_alive():
            return None
        self._thread = None
        result, error = self._outcome[0]
        if error is not None:
            raise error
        if self._stale:
            # It started before the latest action, so it may show the old state.
            self._start()
            return None
        return result


def make_poller(client):
    return BackgroundPoller(client.settings) if isinstance(client, JDClient) else InlinePoller(client)


class DashboardController:
    """Keep the last poll and the operation error's independent lifetime."""

    def __init__(self, client, clock):
        self.client = client
        self.clock = clock
        self.snapshot = Snapshot("CONNECTING...", [], [])
        self.operation_error = None
        self.operation_error_expires = 0.0
        # Feedback for an action whose effect no poll has shown yet.
        self.pending_feedback = None

    def poll(self):
        self.apply(poll_stats(self.client))

    def apply(self, result):
        state, running, unfinished, error = result
        self.pending_feedback = None
        previous = self.snapshot
        # Timestamp completion: a slow request must not make a fresh result old.
        last_success = self.clock() if error is None else previous.last_success_at
        self.snapshot = Snapshot(
            state=state, running_links=running,
            enabled_unfinished_links=unfinished, error=error,
            last_success_at=last_success,
            consecutive_failures=previous.consecutive_failures + 1 if error is not None else 0,
        )

    def expire_error(self, now):
        """Use a sample from the injected clock, reusing the loop start time."""
        if now >= self.operation_error_expires:
            self.operation_error = None

    @property
    def can_toggle(self):
        return self.pending_feedback is None and self.snapshot.state not in ("ERROR", "CONNECTING...")

    @property
    def can_navigate(self):
        return self.snapshot.is_available

    @property
    def toggle_feedback(self):
        if is_controller_active(self.snapshot.state):
            return "STOPPING..."
        return "RESUMING..." if is_controller_paused(self.snapshot.state) else "STARTING..."

    @property
    def display_error(self):
        # A failed poll takes precedence; the operation error can reappear on recovery.
        if self.snapshot.error:
            return self.snapshot.error
        if self.operation_error:
            return self.operation_error
        if self.pending_feedback:
            return self.pending_feedback
        return "LOADING..." if self.snapshot.state == "CONNECTING..." else None

    def set_operation_error(self, message):
        self.operation_error = message
        self.operation_error_expires = self.clock() + OPERATION_ERROR_SECONDS

    def clear_operation_error(self):
        self.operation_error = None
        self.operation_error_expires = 0.0

    def toggle(self):
        """Ignore control while polling is unavailable, including direct callers."""
        if not self.can_toggle:
            return
        try:
            self.client.toggle_state(self.snapshot.state)
            self.clear_operation_error()
        except ServiceError as e:
            logging.getLogger(__name__).debug("Download control failed", exc_info=True)
            self.set_operation_error(f"ERROR: {e}")


def run_loop(client, *, get_key, render, clock, sleep, handle_key=None, on_idle=None,
             handle_view_key=None, handle_action_key=None, poller=None):
    """Run until interrupted, using injected input, rendering and monotonic time."""
    controller = DashboardController(client, clock)
    poller = InlinePoller(client) if poller is None else poller

    def deliver():
        result = poller.take()
        if result is None:
            return False
        controller.apply(result)
        controller.expire_error(clock())
        render(controller.snapshot, controller.display_error)
        return True

    render(controller.snapshot, "LOADING...")
    poller.request()
    deliver()

    while True:
        start_time = clock()
        controller.expire_error(start_time)
        acted = False
        while clock() - start_time < max(client.settings.refresh_rate, MIN_REFRESH_SECONDS):
            deliver()
            if on_idle is not None:
                on_idle(controller.snapshot, controller.display_error)
            key = get_key()
            if handle_view_key is not None and handle_view_key(key, controller.snapshot):
                render(controller.snapshot, controller.display_error)
                continue
            if key == "s" and controller.can_toggle:
                feedback = controller.toggle_feedback
                render(controller.snapshot, feedback)
                controller.toggle()
                controller.pending_feedback = feedback
                if controller.operation_error:
                    render(controller.snapshot, controller.operation_error)
                acted = True
                break
            if handle_action_key is not None and handle_action_key(key, controller.snapshot, controller):
                if controller.operation_error:
                    render(controller.snapshot, controller.operation_error)
                acted = True
                break
            navigated = handle_key is not None and controller.can_navigate and handle_key(key)
            if navigated:
                render(controller.snapshot, controller.display_error)
            # Drain buffered key repeats promptly; polling still has its deadline.
            if not navigated:
                sleep(INPUT_POLL_SECONDS)

        poller.request(fresh=acted)
        if not deliver():
            controller.expire_error(clock())
            render(controller.snapshot, controller.display_error)
