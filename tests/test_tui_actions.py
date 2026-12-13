import io
import unittest
from unittest.mock import MagicMock

from rich.console import Console

from jdsh import tui, tui_actions
from jdsh.config import Settings
from jdsh.errors import ServiceError, StatsError


class _FakeKeyboard:
    def __init__(self, keys):
        self._keys = iter(keys)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get_key(self):
        try:
            return next(self._keys)
        except StopIteration:
            raise KeyboardInterrupt


class TuiActionUnitTests(unittest.TestCase):
    def test_describe_action_maps_shortcuts_and_toggles_enabled(self):
        self.assertEqual(tui_actions.describe_action("e", {"uuid": 1, "enabled": True}), ("disable", "Disabling..."))
        self.assertEqual(tui_actions.describe_action("e", {"uuid": 1, "enabled": False}), ("enable", "Enabling..."))
        self.assertEqual(tui_actions.describe_action("r", {"uuid": 1}), ("resume", "Resuming..."))
        self.assertEqual(tui_actions.describe_action("f", {"uuid": 1}), ("force", "Forcing..."))
        self.assertEqual(tui_actions.describe_action("c", {"uuid": 1}), ("check", "Checking..."))
        self.assertIsNone(tui_actions.describe_action("x", {"uuid": 1}))
        self.assertIsNone(tui_actions.describe_action("e", None))

    def test_execute_link_action_delegates_to_shared_services_and_wraps_errors(self):
        device = MagicMock()
        device.downloads.set_enabled.return_value = True
        device.action.return_value = True
        device.downloads.force_download.return_value = True

        tui_actions.execute_link_action(device, "disable", 10)
        device.downloads.set_enabled.assert_called_once_with(False, [10], [])

        tui_actions.execute_link_action(device, "resume", 10)
        device.action.assert_any_call("/downloadsV2/resumeLinks", [[10], []])

        tui_actions.execute_link_action(device, "force", 10)
        device.downloads.force_download.assert_called_once_with([10], [])

        tui_actions.execute_link_action(device, "check", 10)
        device.action.assert_any_call("/downloadsV2/startOnlineStatusCheck", [[10], []])

        device.action.return_value = False
        with self.assertRaises(ServiceError):
            tui_actions.execute_link_action(device, "check", 10)

        device.downloads.force_download.side_effect = RuntimeError("boom")
        with self.assertRaises(ServiceError):
            tui_actions.execute_link_action(device, "force", 10)


class TuiActionLoopTests(unittest.TestCase):
    def _build_client(self, running=None, unfinished=None):
        client = MagicMock()
        client.settings = Settings(refresh_rate=1.0)
        client.device = MagicMock()
        client.device.downloads.set_enabled.return_value = True
        client.device.downloads.force_download.return_value = True
        client.device.action.return_value = True
        running = [] if running is None else running
        unfinished = [] if unfinished is None else unfinished
        client.fetch_stats.return_value = ("RUNNING", running, unfinished)
        return client

    def test_shortcuts_act_on_selected_link_and_trigger_refresh(self):
        running = [{"uuid": 101, "name": "a.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18}]
        client = self._build_client(running=running)
        now = [0.0]

        def clock():
            return now[0]

        def sleep(seconds):
            now[0] += seconds

        console = Console(file=io.StringIO(), force_terminal=False, width=100, height=24)
        tui.run(client, console=console, keyboard=_FakeKeyboard(["e", "r", "f", "c"]), clock=clock, sleep=sleep)

        client.device.downloads.set_enabled.assert_called_once_with(False, [101], [])
        client.device.action.assert_any_call("/downloadsV2/resumeLinks", [[101], []])
        client.device.downloads.force_download.assert_called_once_with([101], [])
        client.device.action.assert_any_call("/downloadsV2/startOnlineStatusCheck", [[101], []])
        self.assertGreaterEqual(client.fetch_stats.call_count, 5)

    def test_action_error_does_not_crash_tui(self):
        running = [{"uuid": 101, "name": "a.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18}]
        client = self._build_client(running=running)
        client.device.downloads.force_download.return_value = False
        now = [0.0]

        console = Console(file=io.StringIO(), force_terminal=False, width=100, height=24)
        tui.run(client, console=console, keyboard=_FakeKeyboard(["f"]), clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        client.device.downloads.force_download.assert_called_once_with([101], [])
        self.assertGreaterEqual(client.fetch_stats.call_count, 2)

    def test_actions_ignored_during_search_editing_details_and_poll_errors(self):
        running = [{"uuid": 101, "name": "a.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18}]
        client = self._build_client(running=running)
        now = [0.0]
        console = Console(file=io.StringIO(), force_terminal=False, width=100, height=24)

        # Typing 'e', 'r', 'f', 'c' inside search prompt must not trigger actions.
        tui.run(client, console=console, keyboard=_FakeKeyboard(["/", "e", "r", "f", "c", "\x1b"]),
                clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        client.device.downloads.set_enabled.assert_not_called()
        client.device.downloads.force_download.assert_not_called()
        client.device.action.assert_not_called()

        # Poll failure disables actions.
        client.fetch_stats.side_effect = StatsError("offline")
        tui.run(client, console=console, keyboard=_FakeKeyboard(["e", "f", "c"]),
                clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        client.device.downloads.set_enabled.assert_not_called()
        client.device.downloads.force_download.assert_not_called()
        client.device.action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
