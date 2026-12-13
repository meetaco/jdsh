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

    def test_pause_downloads_raises_on_explicit_false(self):
        device = MagicMock()
        device.downloadcontroller.pause_downloads.return_value = False
        with self.assertRaises(ServiceError):
            services.pause_downloads(device, paused=True)


class AccountsCommandTests(unittest.TestCase):
    def test_parser_validates_mutually_exclusive_account_options(self):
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

    def test_list_accounts_omits_username_and_strips_credential_fields(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = [
            {
                "uuid": 101,
                "hostname": "example.com",
                "userName": "alice@example.com",
                "password": "secret-password",
                "enabled": True,
                "valid": True,
                "trafficLeft": -1,
                "validUntil": -1,
            }
        ]

        rows = accounts.list_accounts(device)
        sent_query = device.accounts.list_accounts.call_args[0][0][0]
        self.assertFalse(sent_query["userName"])
        self.assertTrue(sent_query["error"])
        self.assertEqual(len(rows), 1)
        self.assertNotIn("userName", rows[0])
        self.assertNotIn("password", rows[0])
        self.assertEqual(rows[0]["uuid"], 101)

    def test_cmd_accounts_json_never_prints_credentials(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = [
            {
                "uuid": 101,
                "hostname": "example.com",
                "userName": "alice",
                "password": "secret",
                "enabled": True,
                "valid": True,
                "trafficLeft": 2048,
                "validUntil": 0,
            }
        ]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_accounts(device, arguments.parse_args(["accounts", "--json"]))
        raw = stdout.getvalue()
        self.assertNotIn("alice", raw)
        self.assertNotIn("secret", raw)
        parsed = json.loads(raw)
        self.assertEqual(parsed[0]["hostname"], "example.com")

    def test_cmd_accounts_table_rendering_and_sanitization(self):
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
            }
        ]
        buf = io.StringIO()
        cli.cmd_accounts(device, arguments.parse_args(["accounts"]), console=Console(file=buf, width=120))
        output = buf.getvalue()
        self.assertIn("101", output)
        self.assertIn("host.example", output)
        self.assertNotIn("\x1b", output)
        self.assertIn("Unlimited", output)
        self.assertIn("Expired", output)

    def test_cmd_accounts_empty_list(self):
        device = MagicMock()
        device.accounts.list_accounts.return_value = []
        buf = io.StringIO()
        cli.cmd_accounts(device, arguments.parse_args(["accounts"]), console=Console(file=buf, width=120))
        self.assertIn("No hoster accounts configured.", buf.getvalue())

    def test_cmd_accounts_actions_dedupe_and_reject_false(self):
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
                    arguments.parse_args(["accounts", flag, "10", "20", "10"]),
                    console=Console(file=buf, width=120),
                )
                getattr(device.accounts, method).assert_called_once_with([10, 20])
                self.assertIn("2 account IDs", buf.getvalue())

                getattr(device.accounts, method).return_value = False
                with self.assertRaises(ServiceError):
                    cli.cmd_accounts(
                        device,
                        arguments.parse_args(["accounts", flag, "10"]),
                        console=Console(file=io.StringIO(), width=120),
                    )


if __name__ == "__main__":
    unittest.main()
