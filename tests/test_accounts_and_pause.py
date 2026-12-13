import io
import json
import unittest
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import accounts, arguments, cli, services
from jdsh.errors import ServiceError


class PauseCommandTests(unittest.TestCase):
    def test_parser_defaults_to_on_and_accepts_case_insensitive_state(self):
        self.assertEqual(arguments.parse_args(["pause"]).state, "on")
        self.assertEqual(arguments.parse_args(["pause", "on"]).state, "on")
        self.assertEqual(arguments.parse_args(["pause", "OFF"]).state, "off")

    def test_cmd_pause_calls_downloadcontroller_pause_downloads(self):
        device = MagicMock()
        device.downloadcontroller.pause_downloads.return_value = True

        buf = io.StringIO()
        cli.cmd_pause(device, arguments.parse_args(["pause"]), console=Console(file=buf, width=120))
        device.downloadcontroller.pause_downloads.assert_called_once_with(True)
        self.assertIn("Command executed: pause", buf.getvalue())

        device.reset_mock()
        device.downloadcontroller.pause_downloads.return_value = True
        buf2 = io.StringIO()
        cli.cmd_pause(device, arguments.parse_args(["pause", "off"]), console=Console(file=buf2, width=120))
        device.downloadcontroller.pause_downloads.assert_called_once_with(False)
        self.assertIn("Command executed: unpause", buf2.getvalue())

    def test_pause_downloads_raises_on_explicit_false_for_both_directions_and_cli_exits(self):
        for paused in (True, False):
            with self.subTest(paused=paused):
                device = MagicMock()
                device.downloadcontroller.pause_downloads.return_value = False
                with self.assertRaises(ServiceError):
                    services.pause_downloads(device, paused=paused)

        device = MagicMock()
        device.downloadcontroller.pause_downloads.return_value = False
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                cli._execute(cli.cmd_pause, device, arguments.parse_args(["pause"]))
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("did not accept the pause request", stderr.getvalue())


class AccountsCommandTests(unittest.TestCase):
    def test_parser_validates_mutually_exclusive_and_repeated_account_options(self):
        for bad_argv in (
            ["accounts", "--refresh", "1", "--enable", "2"],
            ["accounts", "--disable", "1", "--json"],
            ["accounts", "--refresh", "1", "--json"],
            ["accounts", "--enable", "not-an-id"],
        ):
            with self.subTest(argv=bad_argv), patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as ctx:
                    arguments.parse_args(bad_argv)
                self.assertEqual(ctx.exception.code, 2)

        repeated = arguments.parse_args(["accounts", "--enable", "101", "--enable", "1734000000123"])
        self.assertEqual(repeated.enable, [101, 1734000000123])

    def test_list_accounts_projects_only_safe_fields_and_does_not_share_uuid_list(self):
        seen_queries = []

        def fake_list_accounts(queries):
            query = queries[0]
            seen_queries.append(query)
            query["UUIDList"].append(999)
            return [
                {
                    "uuid": 1734000000123,
                    "hostname": "example.com",
                    "userName": "alice@example.com",
                    "token": "tok-should-not-appear",
                    "nested": {"secret": "nested-should-not-appear"},
                    "enabled": True,
                    "valid": True,
                    "trafficLeft": 2048,
                    "validUntil": 1767225600000,
                }
            ]

        device = MagicMock()
        device.accounts.list_accounts.side_effect = fake_list_accounts

        rows1 = accounts.list_accounts(device)
        rows2 = accounts.list_accounts(device)
        self.assertEqual(len(seen_queries), 2)
        self.assertFalse(seen_queries[0]["userName"])
        self.assertTrue(seen_queries[0]["error"])
        # Second call must receive a fresh empty UUIDList (no mutation leakage).
        self.assertIsNot(seen_queries[0]["UUIDList"], seen_queries[1]["UUIDList"])
        self.assertEqual(rows1, rows2)
        self.assertEqual(rows1[0]["uuid"], 1734000000123)
        for forbidden in ("userName", "token", "nested"):
            self.assertNotIn(forbidden, rows1[0])

    def test_list_accounts_rejects_malformed_responses(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = "not-a-list"
        with self.assertRaises(ServiceError):
            accounts.list_accounts(device)

        device.accounts.list_accounts.return_value = [{"uuid": 1}, None]
        with self.assertRaises(ServiceError):
            accounts.list_accounts(device)

    def test_cmd_accounts_json_never_prints_unlisted_or_nested_fields(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = [
            {
                "uuid": 101,
                "hostname": "example.com",
                "userName": "alice",
                "apiKey": "key-value",
                "extra": {"nested": "hidden"},
                "enabled": True,
                "valid": True,
                "trafficLeft": 2048,
                "validUntil": 1767225600000,
            }
        ]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_accounts(device, arguments.parse_args(["accounts", "--json"]))
        raw = stdout.getvalue()
        for leaked in ("alice", "key-value", "hidden"):
            self.assertNotIn(leaked, raw)
        parsed = json.loads(raw)
        self.assertEqual(parsed[0]["hostname"], "example.com")
        self.assertEqual(parsed[0]["validUntil"], 1767225600000)

    def test_cmd_accounts_table_rendering_handles_timestamps_sizes_fallbacks_and_sanitization(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = [
            {
                "uuid": 101,
                "hostname": "host\x1b[31m.example",
                "enabled": True,
                "valid": False,
                "trafficLeft": -1,
                "validUntil": -1,
                "errorString": "Expired",
            },
            {
                "uuid": None,
                "hostname": "paid.example",
                "enabled": False,
                "valid": True,
                "trafficLeft": 2048,
                "validUntil": 1767225600000,
                "errorType": "TEMP_DISABLED",
            },
            {
                "uuid": 103,
                "hostname": "weird.example",
                "enabled": None,
                "valid": None,
                "trafficLeft": "invalid",
                "validUntil": 0,
                "error": "PLUGIN_ERROR",
            },
        ]
        buf = io.StringIO()
        cli.cmd_accounts(device, arguments.parse_args(["accounts"]), console=Console(file=buf, width=160))
        output = buf.getvalue()
        self.assertIn("101", output)
        self.assertIn("host.example", output)
        self.assertNotIn("\x1b", output)
        self.assertIn("Unlimited", output)
        self.assertIn("Expired", output)
        self.assertIn("2.00 KB", output)
        self.assertIn("2026-01-01", output)
        self.assertIn("UNKNOWN", output)
        self.assertIn("TEMP_DISABLED", output)
        self.assertIn("PLUGIN_ERROR", output)

    def test_cmd_accounts_empty_list(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = []
        buf = io.StringIO()
        cli.cmd_accounts(device, arguments.parse_args(["accounts"]), console=Console(file=buf, width=120))
        self.assertIn("No hoster accounts configured.", buf.getvalue())

    def test_cmd_accounts_actions_dedupe_support_long_ids_and_validate_inputs(self):
        for flag, method in (
            ("--refresh", "refresh_accounts"),
            ("--enable", "enable_accounts"),
            ("--disable", "disable_accounts"),
        ):
            with self.subTest(flag=flag):
                device = MagicMock()
                getattr(device.accounts, method).return_value = True
                buf = io.StringIO()
                cli.cmd_accounts(
                    device,
                    arguments.parse_args(["accounts", flag, "10", "1734000000123", "10"]),
                    console=Console(file=buf, width=120),
                )
                getattr(device.accounts, method).assert_called_once_with([10, 1734000000123])
                self.assertIn("2 account IDs", buf.getvalue())

                getattr(device.accounts, method).return_value = False
                with self.assertRaises(ServiceError):
                    cli.cmd_accounts(
                        device,
                        arguments.parse_args(["accounts", flag, "10"]),
                        console=Console(file=io.StringIO(), width=120),
                    )

        with self.assertRaises(ValueError):
            accounts.apply_account_action(MagicMock(), "unknown", [1])
        with self.assertRaises(ValueError):
            accounts.apply_account_action(MagicMock(), "enable", [])


if __name__ == "__main__":
    unittest.main()
