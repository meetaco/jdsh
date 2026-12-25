import json
import re
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from rich.console import Console

from jdsh import cli, config, doctor, rendering
from jdsh.client import JDClient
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


    def test_interrupted_replace_through_main_exits_130(self):
        with patch.object(cli.config, "load_settings"), patch.object(cli, "JDClient"), \
                patch.object(cli.services, "replace_download", side_effect=KeyboardInterrupt), \
                redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as raised:
                cli.main(["replace", "1", "https://example.com/a"])
        self.assertEqual(raised.exception.code, 130)
        self.assertIn("inspect both before retrying", err.getvalue())


class _Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        rid = re.search(r"rid=(\d+)", self.path)  # myjdapi rejects a mismatched rid.
        body = json.dumps({"data": "ok", "rid": int(rid.group(1)) if rid else 0}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET

    def log_message(self, *args):
        pass


class TimeoutPropagationTests(unittest.TestCase):
    """Use the real myjdapi client: a mock cannot show what the library does."""

    def test_timeout_applies_to_the_connection_and_later_requests(self):
        server = HTTPServer(("127.0.0.1", 0), _Stub)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        seen = []
        real_get, real_post = requests.get, requests.post

        def get(*args, **kwargs):
            seen.append(("GET", kwargs.get("timeout")))
            return real_get(*args, **kwargs)

        def post(*args, **kwargs):
            seen.append(("POST", kwargs.get("timeout")))
            return real_post(*args, **kwargs)

        with patch("requests.get", get), patch("requests.post", post):
            device = JDClient(config.Settings(port=server.server_port, timeout=15)).connect()
            try:
                device.action("/jd/getCoreRevision", [])
            except Exception:
                pass  # The stub's reply is irrelevant; only the request matters.
        self.assertEqual(seen, [("GET", 15), ("POST", 15)])


class TimeoutSettingTests(unittest.TestCase):
    def test_timeout_is_read_from_the_settings_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jdsh.conf"
            path.write_text("[settings]\nTIMEOUT = 15\n", encoding="utf-8")
            self.assertEqual(config.load_settings(path).timeout, 15.0)

    def test_non_numeric_timeout_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jdsh.conf"
            path.write_text("[settings]\nTIMEOUT = abc\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                config.load_settings(path)

    def test_doctor_reports_the_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jdsh.conf"
            path.write_text("[settings]\ntimeout = 15\n", encoding="utf-8")
            report = doctor.run_doctor(client_factory=MagicMock(), settings_path=path)
        self.assertEqual(report["settings"]["timeout"], 15.0)
        output = StringIO()
        rendering.render_doctor(report, console=Console(file=output, width=100))
        self.assertRegex(output.getvalue(), r"Timeout\W+15\.0s")

    def test_invalid_timeout_is_rejected(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                config.Settings(timeout=value)


class KeyHelpTests(unittest.TestCase):
    def test_key_help_fits_the_terminal(self):
        for width in (80, 100):
            with self.subTest(width=width):
                self.assertLessEqual(len(_key_help(width)), width)
