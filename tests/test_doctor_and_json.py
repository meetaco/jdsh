import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import arguments, cli, config, doctor
from jdsh.errors import JDConnectionError


class DoctorTests(unittest.TestCase):
    def test_parser_accepts_doctor_status_and_list_json_flags(self):
        self.assertTrue(arguments.parse_args(["doctor", "--json"]).as_json)
        self.assertFalse(arguments.parse_args(["doctor"]).as_json)
        self.assertTrue(arguments.parse_args(["status", "--json"]).as_json)
        self.assertTrue(arguments.parse_args(["ls", "--json"]).as_json)
        self.assertTrue(arguments.parse_args(["ls", "--packages", "--json"]).as_json)
        self.assertTrue(arguments.parse_args(["list", "-d", "--json"]).as_json)

    def test_run_doctor_succeeds_with_config_file_and_connection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "jdsh.conf"
            cfg.write_text("[settings]\nhost = 127.0.0.1\nport = 3128\nrefresh_rate = 2.0\n", encoding="utf-8")

            device = MagicMock()
            device.action.return_value = 50001
            device.downloadcontroller.get_current_state.return_value = "RUNNING"
            client = MagicMock()
            client.connect.return_value = device

            report = doctor.run_doctor(client_factory=lambda s: client, settings_path=cfg)
            self.assertTrue(report["ok"])
            self.assertEqual(report["configSource"], "file")
            self.assertEqual(report["configPath"], str(cfg))
            self.assertIsNone(report["configError"])
            self.assertTrue(report["connected"])
            self.assertEqual(report["coreRevision"], 50001)
            self.assertEqual(report["controllerState"], "RUNNING")
            self.assertTrue(report["settings"]["isLoopback"])
            self.assertEqual(report["settings"]["refreshRate"], 2.0)

    def test_run_doctor_reports_config_error_without_connecting(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_cfg = Path(tmpdir) / "jdsh.conf"
            bad_cfg.write_text("[settings]\nport = 99999\n", encoding="utf-8")
            factory = MagicMock()

            report = doctor.run_doctor(client_factory=factory, settings_path=bad_cfg)
            self.assertFalse(report["ok"])
            self.assertEqual(report["configSource"], "error")
            self.assertIsNotNone(report["configError"])
            self.assertFalse(report["connected"])
            self.assertIsNone(report["settings"])
            factory.assert_not_called()

    def test_run_doctor_reports_connection_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "jdsh.conf"
            cfg.write_text("[settings]\nhost = 127.0.0.1\nport = 3128\n", encoding="utf-8")
            client = MagicMock()
            client.connect.side_effect = JDConnectionError("connection refused")

            report = doctor.run_doctor(client_factory=lambda s: client, settings_path=cfg)
            self.assertFalse(report["ok"])
            self.assertEqual(report["configSource"], "file")
            self.assertFalse(report["connected"])
            self.assertIn("connection refused", report["connectionError"])

    def test_run_doctor_tolerates_optional_probe_failures(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "jdsh.conf"
            cfg.write_text("[settings]\nhost = 127.0.0.1\nport = 3128\n", encoding="utf-8")
            device = MagicMock()
            device.action.side_effect = RuntimeError("no revision")
            device.downloadcontroller.get_current_state.side_effect = RuntimeError("no state")
            client = MagicMock()
            client.connect.return_value = device

            report = doctor.run_doctor(client_factory=lambda s: client, settings_path=cfg)
            self.assertTrue(report["ok"])
            self.assertTrue(report["connected"])
            self.assertIsNone(report["coreRevision"])
            self.assertIsNone(report["controllerState"])

    def test_cli_doctor_json_exits_nonzero_on_failure(self):
        failing_report = {
            "ok": False,
            "version": "1.0.1",
            "configPath": None,
            "configSource": "default",
            "configError": None,
            "settings": {
                "host": "127.0.0.1",
                "port": 3128,
                "refreshRate": 1.0,
                "allowInsecureRemote": False,
                "isLoopback": True,
            },
            "connected": False,
            "connectionError": "refused",
            "coreRevision": None,
            "controllerState": None,
        }
        with patch.object(doctor, "run_doctor", return_value=failing_report), \
             patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["doctor", "--json"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(json.loads(stdout.getvalue()), failing_report)

    def test_cli_doctor_text_output_sanitizes_values(self):
        ok_report = {
            "ok": True,
            "version": "1.0.1",
            "configPath": None,
            "configSource": "default",
            "configError": None,
            "settings": {
                "host": "127.0.0.1",
                "port": 3128,
                "refreshRate": 1.0,
                "allowInsecureRemote": False,
                "isLoopback": True,
            },
            "connected": True,
            "connectionError": None,
            "coreRevision": 12345,
            "controllerState": "IDLE\x1b[31m",
        }
        buf = io.StringIO()
        with patch.object(doctor, "run_doctor", return_value=ok_report):
            cli.main(["doctor"], console=Console(file=buf, force_terminal=False, width=120))
        output = buf.getvalue()
        self.assertIn("OK", output)
        self.assertIn("127.0.0.1:3128", output)
        self.assertIn("12345", output)
        self.assertIn("IDLE", output)
        self.assertNotIn("\x1b", output)


class StatusAndListJsonTests(unittest.TestCase):
    def test_cmd_status_json_outputs_summary_and_active_links(self):
        device = MagicMock()
        device.downloadcontroller.get_current_state.return_value = "RUNNING"
        device.downloads.query_links.return_value = [
            {
                "name": "a.zip",
                "running": True,
                "finished": False,
                "enabled": True,
                "bytesLoaded": 400,
                "bytesTotal": 1000,
                "speed": 200,
                "eta": 3,
                "status": "Downloading",
            },
            {
                "name": "b.zip",
                "running": False,
                "finished": False,
                "enabled": True,
                "bytesLoaded": 0,
                "bytesTotal": 500,
                "speed": 0,
                "eta": -1,
                "status": None,
            },
        ]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_status(device, arguments.parse_args(["status", "--json"]))
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["state"], "RUNNING")
        self.assertEqual(payload["activeCount"], 1)
        self.assertEqual(payload["enabledUnfinishedCount"], 1)
        self.assertEqual(payload["speed"], 200)
        self.assertEqual(payload["bytesLoaded"], 400)
        self.assertEqual(payload["bytesTotal"], 1000)
        self.assertEqual(payload["bytesRemaining"], 600)
        self.assertEqual(len(payload["active"]), 1)
        self.assertEqual(payload["active"][0]["name"], "a.zip")

    def test_cmd_list_json_and_detail_redacts_urls(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [
            {
                "uuid": 10,
                "name": "secret.zip",
                "url": "https://user:pass@example.com/file.zip?token=tok1",
                "running": False,
                "finished": False,
                "enabled": True,
            }
        ]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_list(device, arguments.parse_args(["ls", "-d", "--json"]))
        rows = json.loads(stdout.getvalue())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["uuid"], 10)
        self.assertNotIn("pass", rows[0]["url"])
        self.assertNotIn("tok1", rows[0]["url"])

    def test_cmd_list_packages_json_outputs_package_summaries(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [
            {
                "uuid": 1,
                "packageUUID": 99,
                "name": "part1.rar",
                "bytesLoaded": 50,
                "bytesTotal": 100,
                "running": False,
                "finished": False,
                "enabled": True,
                "host": "example.com",
            }
        ]
        device.downloads.query_packages.return_value = [{"uuid": 99, "name": "Archive"}]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_list(device, arguments.parse_args(["ls", "--packages", "--json"]))
        packages = json.loads(stdout.getvalue())
        self.assertEqual(len(packages), 1)
        self.assertEqual(packages[0]["uuid"], 99)
        self.assertEqual(packages[0]["name"], "Archive")
        self.assertEqual(packages[0]["linkCount"], 1)


if __name__ == "__main__":
    unittest.main()
