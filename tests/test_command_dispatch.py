"""Every CLI command must reach its handler with all the attributes it reads."""

import io
import unittest
from unittest.mock import MagicMock, patch

from jdsh import arguments, cli, config

# Each command with no optional flags, then with the flags that change the path taken.
COMMAND_LINES = [
    "status", "status --json",
    "list", "ls -d --json", "list --packages",
    "show 1", "why 1", "check 1", "check 1 --force --json", "check --all",
    "grabber", "grabber -d --json",
    "confirm 1", "confirm --package 1", "confirm --all",
    "add https://example.com",
    "start", "stop", "clear", "pause", "pause off",
    "accounts", "accounts --json", "accounts --refresh 1", "accounts --enable 1", "accounts --disable 1",
    "version",
    "enable 1", "disable 1", "resume 1", "force 1", "remove 1", "rm --package 1",
    "reset 1 --yes", "priority high 1", "rename new-name --link 1", "rename new-name --package 1",
    "directory /downloads --package 1", "replace 1 https://example.com",
    "move-completed", "move-completed --disable", "move-completed --incomplete /a --completed /b",
    "extensions status eventscripter", "extensions install eventscripter",
    "extensions enable eventscripter", "extensions disable eventscripter",
    "unskip 1", "move 1 --to 2", "move --package 2 --after 3 --grabber",
    "stopmark", "stopmark 1", "stopmark --clear",
    "connections", "connections --max 3 --per-host off",
    "enable 1 --grabber", "priority low 1 --grabber", "extraction start 1", "extraction cancel 1",
    "limit", "limit 2M", "limit off --json", "extraction", "extraction --json",
    "captcha", "captcha save 1 image.png", "captcha solve 1 abc", "captcha skip 1",
]


class CommandDispatchTests(unittest.TestCase):
    def test_every_command_is_listed(self):
        commands = set(arguments._build_parser_with_commands()[1]) - {"help", "doctor"}
        self.assertEqual({line.split()[0] for line in COMMAND_LINES}, commands)

    def test_every_command_has_a_handler(self):
        commands = set(arguments._build_parser_with_commands()[1]) - {"help", "doctor"}
        self.assertEqual(set(cli._HANDLERS), commands)

    def test_every_command_line_dispatches(self):
        boundaries = ("accounts", "captcha", "connection_limits", "queue_editing", "extensions", "move_completed", "rendering", "speed_limit", "url_inputs")
        services = MagicMock()
        services.download_status.return_value = ("RUNNING", [])
        patches = [patch.object(cli, name, MagicMock()) for name in boundaries]
        patches += [
            patch.object(cli, "services", services),
            patch.object(cli, "JDClient"),
            patch.object(cli.config, "load_settings", return_value=config.Settings()),
        ]
        for active in patches:
            active.start()
            self.addCleanup(active.stop)

        for line in COMMAND_LINES:
            with self.subTest(command=line), patch("sys.stderr", new_callable=io.StringIO) as stderr:
                try:
                    cli.main(line.split())
                except SystemExit:
                    self.fail(stderr.getvalue())

    def test_validation_errors_show_the_command_usage(self):
        for argv in (["list", "--reverse"], ["check"], ["add"]):
            with self.subTest(argv=argv), patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit):
                    arguments.parse_args(argv)
                self.assertIn(f"usage: jd {argv[0]} ", stderr.getvalue())

    def test_invalid_ids_exit_two_with_the_validator_message(self):
        for argv in (["enable", "x"], ["accounts", "--refresh", "x"]):
            with self.subTest(argv=argv), patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as caught:
                    arguments.parse_args(argv)
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("ID", stderr.getvalue())
