"""Marks, shared actions on them, and polling that never blocks the input thread."""

import io
import threading
import unittest
from unittest.mock import MagicMock

from rich.console import Console

from jdsh import tui, tui_actions, tui_runtime
from jdsh.client import JDClient
from jdsh.config import Settings
from jdsh.errors import JDConnectionError
from jdsh.tui_marks import Marks

from test_tui_actions import _FakeKeyboard


def link(uuid, package, **extra):
    return {"uuid": uuid, "packageUUID": package, "name": f"{uuid}.zip", "enabled": True, **extra}


class MarksTests(unittest.TestCase):
    def test_toggle_and_targets_drop_links_held_by_a_marked_package(self):
        marks, rows = Marks(), [link(1, 10), link(2, 20)]
        marks.toggle_link(rows[0])
        marks.toggle_link(rows[1])
        marks.toggle_package(rows[1])
        self.assertEqual(marks.targets(rows), ([1], [20]))
        marks.toggle_package(rows[1])
        marks.toggle_link(rows[1])
        self.assertEqual(marks.targets(rows), ([1], []))
        marks.clear()
        self.assertFalse(marks)

    def test_rows_without_ids_cannot_be_marked(self):
        marks = Marks()
        for row in (None, {}):
            marks.toggle_link(row)
            marks.toggle_package(row)
        self.assertFalse(marks)

    def test_enable_or_disable_follows_the_listed_marked_links(self):
        for rows, expected in (([], "enable"), ([link(1, 10)], "disable"),
                               ([link(1, 10), link(2, 10, enabled=False)], "enable")):
            with self.subTest(rows=rows):
                self.assertEqual(tui_actions.describe_marked_action("e", rows)[0], expected)
        self.assertIsNone(tui_actions.describe_marked_action("x", []))


class MarkLoopTests(unittest.TestCase):
    def run_keys(self, keys):
        client = MagicMock()
        client.settings = Settings()
        client.fetch_stats.return_value = ("RUNNING", [link(1, 10), link(2, 20), link(3, 20)], [])
        now = [0.0]
        tui.run(client, console=Console(file=io.StringIO(), width=100, height=24),
                keyboard=_FakeKeyboard(keys), clock=lambda: now[0],
                sleep=lambda s: now.__setitem__(0, now[0] + s))
        return client.device

    def test_action_covers_marked_links_and_packages(self):
        device = self.run_keys([" ", "j", "p", "f"])
        device.downloads.force_download.assert_called_once_with([1], [20])

    def test_check_passes_packages_and_escape_returns_to_the_selected_link(self):
        device = self.run_keys(["p", "c", "escape", "c"])
        self.assertEqual([call.args[1] for call in device.action.call_args_list],
                         [[[], [10]], [[1], []]])

    def test_marked_rows_are_flagged_and_counted(self):
        marks = Marks()
        marks.toggle_package(link(2, 20))
        output = io.StringIO()
        console = Console(file=output, width=120, height=24, color_system=None)
        console.print(tui.generate_layout("RUNNING", [link(2, 20)], [], marks=marks,
                                          height=24, width=120))
        self.assertIn("* 2.zip", output.getvalue())
        self.assertIn("Marked: 1 package(s)", output.getvalue())


class BackgroundPollerTests(unittest.TestCase):
    def wait(self, poller):
        poller._thread.join(5)
        return poller.take()

    def test_slow_poll_does_not_block_and_a_fresh_request_discards_it(self):
        release, client = threading.Event(), MagicMock()
        results = iter([("OLD", [], []), ("NEW", [], [])])

        def fetch():
            release.wait(5)
            return next(results)

        client.fetch_stats.side_effect = fetch
        factory = MagicMock(return_value=client)
        poller = tui_runtime.BackgroundPoller(Settings(), factory)
        poller.request()
        self.assertIsNone(poller.take())
        poller.request(fresh=True)
        release.set()
        self.assertIsNone(self.wait(poller))
        self.assertEqual(self.wait(poller), ("NEW", [], [], None))
        self.assertIsNone(poller.take())
        factory.assert_called_once()

    def test_failed_connection_is_reported_and_retried(self):
        client = MagicMock()
        client.connect.side_effect = [JDConnectionError("refused"), None]
        client.fetch_stats.return_value = ("RUNNING", [], [])
        poller = tui_runtime.BackgroundPoller(Settings(), MagicMock(return_value=client))
        poller.request()
        self.assertEqual(self.wait(poller), ("ERROR", [], [], "ERROR: refused"))
        poller.request()
        self.assertEqual(self.wait(poller), ("RUNNING", [], [], None))

    def test_unexpected_failure_reaches_the_input_thread(self):
        client = MagicMock()
        client.fetch_stats.side_effect = RuntimeError("programming failure")
        poller = tui_runtime.BackgroundPoller(Settings(), MagicMock(return_value=client))
        poller.request()
        with self.assertRaisesRegex(RuntimeError, "programming failure"):
            self.wait(poller)

    def test_only_a_real_client_polls_in_the_background(self):
        self.assertIsInstance(tui_runtime.make_poller(JDClient(api=MagicMock())),
                              tui_runtime.BackgroundPoller)
        self.assertIsInstance(tui_runtime.make_poller(MagicMock()), tui_runtime.InlinePoller)


if __name__ == "__main__":
    unittest.main()
