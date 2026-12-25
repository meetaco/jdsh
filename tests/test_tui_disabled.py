"""Listing disabled links in the dashboard so they can be enabled again."""

import io
import unittest
from unittest.mock import MagicMock

from rich.console import Console

from jdsh import tui
from jdsh.client import JDClient
from jdsh.config import Settings

from test_tui_actions import _FakeKeyboard


def link(uuid, **extra):
    return {"uuid": uuid, "packageUUID": 10, "name": f"{uuid}.zip", "enabled": True, **extra}


def screen(rows, **kwargs):
    output = io.StringIO()
    console = Console(file=output, width=120, height=40, color_system=None)
    console.print(tui.generate_layout("STOPPED", [], rows, height=40, width=120, **kwargs))
    return output.getvalue()


class FetchTests(unittest.TestCase):
    def test_disabled_links_are_returned_in_queue_order_and_marked_false(self):
        client = JDClient.__new__(JDClient)
        client.device = MagicMock()
        links = [link(1), {"uuid": 2, "name": "2.zip"}, link(3, enabled=False),
                 link(4, enabled=False, finished=True), link(5)]
        client.device.downloads.query_links.return_value = links

        _, _, queued = client.fetch_stats()

        self.assertEqual([(row["uuid"], row["enabled"]) for row in queued],
                         [(1, True), (2, False), (3, False), (5, True)])
        self.assertNotIn("enabled", links[1])


class LayoutTests(unittest.TestCase):
    rows = [link(1), link(2, enabled=False), link(3, enabled=False, status="Skipped")]

    def test_disabled_links_are_hidden_by_default(self):
        text = screen(self.rows)
        self.assertIn("Enabled Unfinished Links", text)
        self.assertIn("Enabled unfinished: 1", text)
        self.assertNotIn("2.zip", text)

    def test_disabled_links_are_labelled_but_not_counted_as_enabled(self):
        text = screen(self.rows, show_disabled=True)
        self.assertIn("Unfinished Links", text)
        self.assertNotIn("Enabled Unfinished Links", text)
        self.assertIn("Enabled unfinished: 1", text)
        self.assertIn("2.zip", text)
        self.assertIn("Disabled: Skipped", text)

    def test_blank_status_has_no_trailing_colon(self):
        text = screen([link(2, enabled=False, status=" \n")], show_disabled=True)
        self.assertIn("Disabled", text)
        self.assertNotIn("Disabled:", text)


class KeyTests(unittest.TestCase):
    def run_keys(self, keys):
        client = MagicMock()
        client.settings = Settings()
        client.fetch_stats.return_value = ("STOPPED", [], [link(1), link(2, enabled=False)])
        now = [0.0]
        tui.run(client, console=Console(file=io.StringIO(), width=100, height=24),
                keyboard=_FakeKeyboard(keys), clock=lambda: now[0],
                sleep=lambda s: now.__setitem__(0, now[0] + s))
        return client.device.downloads.set_enabled

    def test_a_reveals_a_disabled_link_that_e_enables(self):
        self.run_keys(["a", "j", "e"]).assert_called_once_with(True, [2], [])

    def test_a_again_hides_it(self):
        self.run_keys(["a", "a", "j", "e"]).assert_called_once_with(False, [1], [])

    def test_marked_disabled_link_is_enabled_while_listed(self):
        self.run_keys(["a", " ", "j", " ", "e"]).assert_called_once_with(True, [1, 2], [])

    def test_hiding_a_marked_disabled_link_does_not_flip_e(self):
        self.run_keys(["a", " ", "j", " ", "a", "e"]).assert_called_once_with(True, [1, 2], [])

    def test_hidden_disabled_links_of_a_marked_package_do_not_flip_e(self):
        self.run_keys(["p", "e"]).assert_called_once_with(False, [], [10])

    def test_a_is_text_while_editing_a_search(self):
        self.run_keys(["/", "a", "escape", "j", "e"]).assert_called_once_with(False, [1], [])


if __name__ == "__main__":
    unittest.main()
