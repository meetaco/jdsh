import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jdsh import cli, config
from jdsh.errors import ConfigError
from jdsh.tui import _key_help


class InterruptTests(unittest.TestCase):
    def test_interrupt_exits_130_without_traceback(self):
        with patch.object(cli, "_main", side_effect=KeyboardInterrupt), redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as raised:
                cli.main(["check", "1"])
        self.assertEqual(raised.exception.code, 130)
        self.assertIn("Interrupted.", err.getvalue())

    def test_interrupted_replace_says_what_to_inspect(self):
        args = SimpleNamespace(uuid="1", url="https://example.com/a")
        with patch.object(cli.services, "replace_download", side_effect=KeyboardInterrupt), \
                redirect_stderr(StringIO()) as err:
            with self.assertRaises(KeyboardInterrupt):
                cli.cmd_replace(object(), args)
        self.assertIn("inspect both before retrying", err.getvalue())


class TimeoutSettingTests(unittest.TestCase):
    def test_timeout_is_read_from_the_settings_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jdsh.conf"
            path.write_text("[settings]\nTIMEOUT = 15\n", encoding="utf-8")
            self.assertEqual(config.load_settings(path).timeout, 15.0)

    def test_invalid_timeout_is_rejected(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                config.Settings(timeout=value)


class KeyHelpTests(unittest.TestCase):
    def test_key_help_fits_the_terminal(self):
        for width in (80, 100):
            with self.subTest(width=width):
                self.assertLessEqual(len(_key_help(width)), width)
