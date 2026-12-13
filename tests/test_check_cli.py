import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from rich.console import Console

from jdsh import cli, rendering, services
from jdsh.client import CHECK_LINK_STATE_QUERY, start_online_status_check


class CheckCommandTests(unittest.TestCase):
    @staticmethod
    def check_query(link_id):
        query = CHECK_LINK_STATE_QUERY.copy()
        query["linkUUIDs"] = [link_id]
        return query

    @staticmethod
    def link(status_id, label=None):
        status = {"id": status_id}
        if label is not None:
            status["label"] = label
        return {
            "uuid": 123,
            "name": "file.zip",
            "advancedStatus": {"AvailableStatus": status},
        }

    def test_start_online_status_check_uses_downloadsv2_endpoint(self):
        device = MagicMock()
        start_online_status_check(device, [123])
        device.action.assert_called_once_with(
            "/downloadsV2/startOnlineStatusCheck",
            [[123], []],
        )

    def test_check_waits_for_unchecked_then_returns_offline(self):
        device = MagicMock()
        device.downloads.query_links.side_effect = [
            [self.link("TRUE", "Online")],
            [self.link("UNCHECKED")],
            [self.link("FALSE", "Offline")],
        ]
        output = io.StringIO()
        console = Console(file=output, force_terminal=False, width=120)

        with patch.object(rendering, "Console", return_value=console), \
             patch.object(services.time, "monotonic", side_effect=[0.0, 0.1, 0.2, 0.3]), \
             patch.object(services.time, "sleep"):
            cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, as_json=False))

        self.assertEqual(device.downloads.query_links.call_args_list, [
            call([self.check_query(123)]),
            call([self.check_query(123)]),
            call([self.check_query(123)]),
        ])
        device.action.assert_called_once_with(
            "/downloadsV2/startOnlineStatusCheck", [[123], []]
        )
        device.downloads.force_download.assert_not_called()
        rendered = output.getvalue()
        self.assertIn("file.zip", rendered)
        self.assertIn("FALSE (Offline)", rendered)

    def test_fast_same_result_is_accepted_after_grace_period(self):
        device = MagicMock()
        device.downloads.query_links.side_effect = [
            [self.link("TRUE", "Online")],
            [self.link("TRUE", "Online")],
            [self.link("TRUE", "Online")],
            [self.link("TRUE", "Online")],
        ]
        times = [0.0, 0.1, 0.2, 1.1]

        with patch.object(services.time, "monotonic", side_effect=times), \
             patch.object(services.time, "sleep"), \
             patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, as_json=True))

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["availableStatus"]["id"], "TRUE")
        device.downloads.force_download.assert_not_called()

    def test_force_flag_only_forces_unfinished_online_link(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [dict(self.link("TRUE"), finished=False, running=False)]

        with patch.object(services.time, "monotonic", side_effect=[0.0, 1.1]), \
             patch.object(services.time, "sleep"), \
             patch("sys.stdout", new_callable=io.StringIO):
            cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, force=True, as_json=True))

        device.downloads.force_download.assert_called_once_with([123], [])

    def test_force_flag_skips_offline_and_unknown_finished_state(self):
        for link in (dict(self.link("FALSE"), finished=False, running=False),
                     self.link("TRUE"),
                     dict(self.link("TRUE"), finished=False, running=True)):
            with self.subTest(link=link):
                device = MagicMock()
                device.downloads.query_links.return_value = [link]
                with patch.object(services.time, "monotonic", side_effect=[0.0, 1.1]), \
                     patch.object(services.time, "sleep"), \
                     patch("sys.stdout", new_callable=io.StringIO):
                    cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, force=True, as_json=True))
                device.downloads.force_download.assert_not_called()

    def test_force_flag_skips_completed_link(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [dict(self.link("TRUE"), finished=True, running=False)]
        with patch.object(services.time, "monotonic", side_effect=[0.0, 1.1]), \
             patch.object(services.time, "sleep"), \
             patch("sys.stdout", new_callable=io.StringIO):
            cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, force=True, as_json=True))
        device.downloads.force_download.assert_not_called()

    def test_force_failure_still_renders_refreshed_availability(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [dict(self.link("TRUE", "Online"), finished=False, running=False)]
        device.downloads.force_download.side_effect = RuntimeError("endpoint unavailable")
        output = io.StringIO()
        console = Console(file=output, force_terminal=False, width=120)

        with patch.object(rendering, "Console", return_value=console), \
             patch.object(services.time, "monotonic", side_effect=[0.0, 1.1]), \
             patch.object(services.time, "sleep"), \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, force=True, as_json=False))

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("TRUE (Online)", output.getvalue())
        self.assertIn("Failed to force download", stderr.getvalue())

    def test_missing_link_is_reported_cleanly_without_starting_check(self):
        device = MagicMock()
        device.downloads.query_links.return_value = []

        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(cli.cmd_check, device, SimpleNamespace(id=999, as_json=False))

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Download link ID not found: 999", stderr.getvalue())
        device.action.assert_not_called()

    def test_start_failure_is_reported_cleanly(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [self.link("TRUE", "Online")]
        device.action.side_effect = RuntimeError("endpoint unavailable")

        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, as_json=False))

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Failed to start online status check", stderr.getvalue())

    def test_check_times_out_if_status_stays_unchecked(self):
        device = MagicMock()
        device.downloads.query_links.side_effect = [
            [self.link("TRUE", "Online")],
            [self.link("UNCHECKED")],
            [self.link("UNCHECKED")],
            [self.link("UNCHECKED")],
        ]

        with patch.object(services, "CHECK_TIMEOUT_SECONDS", 0.5), \
             patch.object(services.time, "monotonic", side_effect=[0.0, 0.1, 0.2, 0.6]), \
             patch.object(services.time, "sleep"), \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(cli.cmd_check, device, SimpleNamespace(id=123, as_json=False))

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("timed out after 0.5s", stderr.getvalue())

    def test_check_all_submits_every_id_in_one_action_and_returns_immediately(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [
            {"uuid": 123},
            {"uuid": 456},
            {"uuid": 789},
        ]

        with patch.object(services.time, "sleep") as sleep, \
             patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli._execute(
                cli.cmd_check,
                device,
                SimpleNamespace(id=None, all_links=True, as_json=False),
            )

        device.downloads.query_links.assert_called_once_with([{"uuid": True}])
        device.action.assert_called_once_with(
            "/downloadsV2/startOnlineStatusCheck",
            [[123, 456, 789], []],
        )
        sleep.assert_not_called()
        device.downloads.force_download.assert_not_called()
        self.assertIn("Started online status check for 3 links", stdout.getvalue())
        self.assertIn("background", stdout.getvalue())

    def test_check_all_json_reports_queued_count(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [{"uuid": 123}, {"uuid": 456}]

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli._execute(
                cli.cmd_check,
                device,
                SimpleNamespace(id=None, all_links=True, as_json=True),
            )

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload, {"linkCount": 2, "started": True})
        device.action.assert_called_once_with(
            "/downloadsV2/startOnlineStatusCheck",
            [[123, 456], []],
        )

    def test_check_all_empty_queue_does_not_call_start_endpoint(self):
        device = MagicMock()
        device.downloads.query_links.return_value = []

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli._execute(
                cli.cmd_check,
                device,
                SimpleNamespace(id=None, all_links=True, as_json=False),
            )

        self.assertIn("No download links to check", stdout.getvalue())
        device.action.assert_not_called()

    def test_check_all_query_failure_is_reported_cleanly(self):
        device = MagicMock()
        device.downloads.query_links.side_effect = RuntimeError("query unavailable")

        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(
                    cli.cmd_check,
                    device,
                    SimpleNamespace(id=None, all_links=True, as_json=False),
                )

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Failed to query download links", stderr.getvalue())
        device.action.assert_not_called()

    def test_check_all_start_failure_is_reported_cleanly(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [{"uuid": 123}, {"uuid": 456}]
        device.action.side_effect = RuntimeError("endpoint unavailable")

        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(
                    cli.cmd_check,
                    device,
                    SimpleNamespace(id=None, all_links=True, as_json=False),
                )

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Failed to start online status check", stderr.getvalue())

    def test_render_check_formats_availability_variants(self):
        from jdsh import rendering

        cases = (
            ({"id": "FALSE", "label": "Offline"}, "FALSE (Offline)", None),
            ({"id": "TRUE", "label": "TRUE"}, "TRUE", "TRUE (TRUE)"),
            ({"id": "TRUE"}, "TRUE", "TRUE ("),
            ({"id": "TRUE", "label": ""}, "TRUE", "TRUE ("),
            (None, "UNKNOWN", None),
        )
        for status, expected, unexpected in cases:
            with self.subTest(status=status):
                output = io.StringIO()
                rendering.render_check(
                    {"uuid": 123, "name": "file.zip", "availableStatus": status},
                    console=Console(file=output, force_terminal=False, width=120),
                )
                text = output.getvalue()
                self.assertIn("Availability", text)
                self.assertIn(expected, text)
                if unexpected is not None:
                    self.assertNotIn(unexpected, text)


if __name__ == "__main__":
    unittest.main()
