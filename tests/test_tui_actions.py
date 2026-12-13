import io
import unittest
from unittest.mock import MagicMock

from rich.console import Console

from jdsh import tui, tui_actions, tui_navigation, tui_runtime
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
    def test_describe_action_maps_shortcuts_and_requires_explicit_bool_for_toggle(self):
        self.assertEqual(tui_actions.describe_action("e", {"uuid": 1, "enabled": True}), ("disable", "Disabling..."))
        self.assertEqual(tui_actions.describe_action("e", {"uuid": 1, "enabled": False}), ("enable", "Enabling..."))
        self.assertIsNone(tui_actions.describe_action("e", {"uuid": 1}))
        self.assertIsNone(tui_actions.describe_action("e", {"uuid": 1, "enabled": None}))
        self.assertEqual(tui_actions.describe_action("r", {"uuid": 1}), ("resume", "Resuming..."))
        self.assertEqual(tui_actions.describe_action("f", {"uuid": 1}), ("force", "Forcing..."))
        self.assertEqual(tui_actions.describe_action("c", {"uuid": 1}), ("check", "Checking..."))
        self.assertIsNone(tui_actions.describe_action("x", {"uuid": 1}))
        self.assertIsNone(tui_actions.describe_action("e", None))

    def test_navigation_selected_row_returns_none_when_empty(self):
        nav = tui_navigation.Navigation()
        self.assertIsNone(nav.selected_row)
        nav.sync([{"uuid": 1, "name": "a.zip"}], [])
        self.assertEqual(nav.selected_row["uuid"], 1)
        nav.sync([], [])
        self.assertIsNone(nav.selected_row)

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

        device.downloads.force_download.return_value = False
        with self.assertRaises(ServiceError):
            tui_actions.execute_link_action(device, "force", 10)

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
        client.device.downloads.query_links.return_value = [{"uuid": 101, "name": "a.zip", "enabled": True}]
        client.device.downloadcontroller.get_current_state.return_value = "RUNNING"
        running = [] if running is None else running
        unfinished = [] if unfinished is None else unfinished
        client.fetch_stats.return_value = ("RUNNING", running, unfinished)
        return client

    def test_shortcuts_act_on_selected_link_including_enable_and_disable_toggle(self):
        running = [{"uuid": 101, "name": "a.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18}]
        disabled = [{"uuid": 101, "name": "a.zip", "enabled": False, "bytesLoaded": 10, "bytesTotal": 100, "speed": 0, "eta": -1}]
        client = self._build_client(running=running)
        client.fetch_stats.side_effect = [
            ("RUNNING", running, []),
            ("RUNNING", disabled, []),
            ("RUNNING", running, []),
            ("RUNNING", running, []),
            ("RUNNING", running, []),
            ("RUNNING", running, []),
        ]
        now = [0.0]

        console = Console(file=io.StringIO(), force_terminal=False, width=100, height=24)
        tui.run(
            client,
            console=console,
            keyboard=_FakeKeyboard(["e", "e", "r", "f", "c"]),
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
        )

        self.assertEqual(client.device.downloads.set_enabled.call_count, 2)
        client.device.downloads.set_enabled.assert_any_call(False, [101], [])
        client.device.downloads.set_enabled.assert_any_call(True, [101], [])
        client.device.action.assert_any_call("/downloadsV2/resumeLinks", [[101], []])
        client.device.downloads.force_download.assert_called_once_with([101], [])
        client.device.action.assert_any_call("/downloadsV2/startOnlineStatusCheck", [[101], []])
        self.assertGreaterEqual(client.fetch_stats.call_count, 6)

    def test_action_error_renders_error_banner_and_expires_after_timeout(self):
        running = [{"uuid": 101, "name": "a.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18}]
        client = self._build_client(running=running)
        client.device.downloads.force_download.return_value = False
        now = [0.0]
        rendered_overrides = []

        def fake_render(snapshot, override_status, *, refresh=False):
            rendered_overrides.append(override_status)

        def handle_action(key, snapshot, controller):
            if key != "f":
                return False
            try:
                tui_actions.execute_link_action(client.device, "force", 101)
                controller.clear_operation_error()
            except ServiceError as error:
                controller.set_operation_error(f"ERROR: {error}")
            return True

        keys = iter(["f", None, None, None, None, None, None])

        def get_key():
            try:
                value = next(keys)
            except StopIteration:
                raise KeyboardInterrupt
            if value is None:
                now[0] += tui_runtime.OPERATION_ERROR_SECONDS + 1.0
            return value

        try:
            tui_runtime.run_loop(
                client,
                get_key=get_key,
                render=fake_render,
                clock=lambda: now[0],
                sleep=lambda s: now.__setitem__(0, now[0] + s),
                handle_action_key=handle_action,
            )
        except KeyboardInterrupt:
            pass

        self.assertTrue(any(isinstance(msg, str) and msg.startswith("ERROR:") for msg in rendered_overrides))
        self.assertIsNone(rendered_overrides[-1])

    def test_actions_respect_filtered_selection_and_ignore_details_search_and_mid_session_poll_failure(self):
        running = [
            {"uuid": 101, "name": "alpha.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18},
            {"uuid": 202, "name": "beta.zip", "enabled": True, "bytesLoaded": 10, "bytesTotal": 100, "speed": 5, "eta": 18},
        ]
        client = self._build_client(running=running)
        now = [0.0]
        console = Console(file=io.StringIO(), force_terminal=False, width=100, height=24)

        # 1) Search for 'beta', press Enter, then press 'f' -> must target 202 (not 101).
        tui.run(
            client,
            console=console,
            keyboard=_FakeKeyboard(["/", "b", "e", "t", "a", "\n", "f"]),
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
        )
        client.device.downloads.force_download.assert_called_once_with([202], [])

        # 2) Opening details with 'd' blocks 'e'/'r'/'f'/'c' until closed.
        client.device.downloads.set_enabled.reset_mock()
        client.device.downloads.force_download.reset_mock()
        client.device.action.reset_mock()
        tui.run(
            client,
            console=console,
            keyboard=_FakeKeyboard(["d", "e", "r", "f", "c", "q"]),
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
        )
        client.device.downloads.set_enabled.assert_not_called()
        client.device.downloads.force_download.assert_not_called()
        client.device.action.assert_not_called()

        # 3) Mid-session poll failure (success first, then StatsError) must suppress actions.
        client.fetch_stats.side_effect = [
            ("RUNNING", running, []),
            StatsError("offline"),
            StatsError("offline"),
        ]
        now[0] = 0.0
        keys = iter([None, "e", "f", "c"])

        def advancing_key():
            try:
                value = next(keys)
            except StopIteration:
                raise KeyboardInterrupt
            if value is None:
                now[0] += 2.0  # Force a refresh poll that fails with StatsError.
            return value

        kbd = _FakeKeyboard([])
        kbd.get_key = advancing_key
        tui.run(
            client,
            console=console,
            keyboard=kbd,
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
        )
        client.device.downloads.set_enabled.assert_not_called()
        client.device.downloads.force_download.assert_not_called()
        client.device.action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
