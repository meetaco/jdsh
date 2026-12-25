"""Settings file selection and commands that answer without a connection."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import cli, config
from jdsh.errors import ConfigError, JDConnectionError


def run(argv):
    output = io.StringIO()
    cli.main(argv, console=Console(file=output, width=200, color_system=None))
    return output.getvalue()


class SettingsSelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.first = Path(directory.name) / "first.conf"
        self.second = Path(directory.name) / "second.conf"
        self.first.write_text("[settings]\nport = 1111\n")
        self.second.write_text("[settings]\nport = 2222\n")

    def test_environment_selects_file_and_explicit_path_wins(self):
        with patch.dict(os.environ, {"JDSH_CONFIG": str(self.first)}):
            self.assertEqual(config.load_settings().port, 1111)
            self.assertEqual(config.load_settings(self.second).port, 2222)

    def test_empty_environment_value_is_ignored(self):
        with patch.dict(os.environ, {"JDSH_CONFIG": ""}), \
                patch.object(config.Path, "home", return_value=self.first.parent):
            self.assertEqual(config.load_settings(), config.Settings())

    def test_config_option_reaches_doctor(self):
        report = {"ok": True}
        with patch.object(cli.doctor, "run_doctor", return_value=report) as doctor, \
                patch.object(cli.rendering, "render_doctor"):
            run(["--config", str(self.first), "doctor"])
        self.assertEqual(doctor.call_args.kwargs["settings_path"], self.first)

    def test_missing_environment_file_is_an_error(self):
        with patch.dict(os.environ, {"JDSH_CONFIG": str(self.first) + ".missing"}):
            with self.assertRaises(ConfigError):
                config.load_settings()

    def test_config_option_reaches_the_client(self):
        for argv in (["--config", str(self.second), "start"],
                     [f"--config={self.second}", "start"],
                     ["--config", str(self.first), f"--config={self.second}", "start"]):
            with self.subTest(argv=argv), patch.object(cli, "JDClient") as client:
                run(argv)
                self.assertEqual(client.call_args.args[0].port, 2222)

    def test_config_option_without_path_exits_two(self):
        for argv in (["--config"], ["--config=", "ls"]):
            with self.subTest(argv=argv), patch("sys.stderr", new_callable=io.StringIO), \
                    patch.object(cli, "JDClient") as client:
                with self.assertRaises(SystemExit) as caught:
                    run(argv)
                self.assertEqual(caught.exception.code, 2)
                client.assert_not_called()


class VersionTests(unittest.TestCase):
    def test_command_reports_a_missing_settings_file(self):
        with patch.object(cli, "JDClient") as client, \
                patch("sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as caught:
                run(["--config", "/nonexistent/jdsh.conf", "version"])
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("Cannot read settings file", stderr.getvalue())
        client.assert_not_called()

    def test_flag_never_reads_settings_or_connects(self):
        for flag in ("--version", "-V"):
            with self.subTest(flag=flag), patch.object(cli, "JDClient") as client, \
                    patch.object(cli.config, "load_settings") as settings:
                self.assertIn(f"JDSH v{config.VERSION}", run([flag]))
                client.assert_not_called()
                settings.assert_not_called()

    def test_command_reports_shell_version_when_offline(self):
        client = MagicMock()
        client.return_value.connect.side_effect = JDConnectionError("refused")
        with patch.object(cli, "JDClient", client), \
                patch.object(cli.config, "load_settings", return_value=config.Settings()):
            output = run(["version"])
        self.assertIn(f"JDSH v{config.VERSION}", output)
        self.assertIn("JD Core: Unknown", output)


if __name__ == "__main__":
    unittest.main()
