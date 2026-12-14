"""Tests for jd move-completed argument parsing, config API updates, and script generation."""

import io
import json
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import arguments, cli, move_completed
from jdsh.errors import ServiceError


class FakeConfigDevice:
    def __init__(
        self,
        *,
        default_folder="/downloads",
        cleanup_action="ON_PACKAGE_READY",
        es_installed=True,
        es_enabled=False,
        scripts=None,
        reject_key=None,
    ):
        self.requests = []
        self.reject_key = reject_key
        self.general = [
            {
                "interfaceName": move_completed.GENERAL_SETTINGS_INTERFACE,
                "storage": "cfg/org.jdownloader.settings.GeneralSettings",
                "key": "DefaultDownloadFolder",
                "value": default_folder,
            },
            {
                "interfaceName": move_completed.GENERAL_SETTINGS_INTERFACE,
                "storage": "cfg/org.jdownloader.settings.GeneralSettings",
                "key": "CleanupAfterDownloadAction",
                "value": cleanup_action,
            },
        ]
        if es_installed:
            self.eventscripter = [
                {
                    "interfaceName": move_completed.EVENT_SCRIPTER_INTERFACE,
                    "storage": "cfg/org.jdownloader.extensions.eventscripter.EventScripterExtension",
                    "key": "Enabled",
                    "value": es_enabled,
                },
                {
                    "interfaceName": move_completed.EVENT_SCRIPTER_INTERFACE,
                    "storage": "cfg/org.jdownloader.extensions.eventscripter.EventScripterExtension",
                    "key": "Scripts",
                    "value": [] if scripts is None else list(scripts),
                },
            ]
        else:
            self.eventscripter = []

    def action(self, endpoint, params):
        self.requests.append((endpoint, params))
        if endpoint == "/config/query":
            query = params[0]
            iface = query["configInterface"]
            if iface == move_completed.GENERAL_SETTINGS_INTERFACE:
                return [dict(item) for item in self.general]
            if iface == move_completed.EVENT_SCRIPTER_INTERFACE:
                return [dict(item) for item in self.eventscripter]
            return []
        if endpoint == "/config/set":
            iface, _storage, key, value = params
            if self.reject_key and key.casefold() == self.reject_key.casefold():
                return False
            entries = self.general if iface == move_completed.GENERAL_SETTINGS_INTERFACE else self.eventscripter
            for entry in entries:
                if entry["key"].casefold() == key.casefold():
                    entry["value"] = value
                    return True
            return False
        raise AssertionError(f"Unexpected endpoint: {endpoint}")


class MoveCompletedTests(unittest.TestCase):
    def test_invalid_cli_arguments_never_load_settings_or_connect(self):
        cases = (
            ["move-completed", "--incomplete", "/downloads/incomplete"],
            ["move-completed", "--completed", "/downloads/complete"],
            ["move-completed", "--incomplete", "relative", "--completed", "/downloads/complete"],
            ["move-completed", "--incomplete", "/downloads/incomplete", "--completed", "relative"],
            ["move-completed", "--incomplete", "/downloads/same", "--completed", "/downloads/same/"],
            ["move-completed", "--incomplete", "/downloads/inc", "--completed", r"C:\Downloads\comp"],
            ["move-completed", "--incomplete", r"C:\Downloads\same", "--completed", r"c:\downloads\same\\"],
            ["move-completed", "--disable", "--incomplete", "/a", "--completed", "/b"],
            ["move-completed", "--disable", "--keep-default"],
            ["move-completed", "--keep-default"],
            ["move-completed", "--keep-cleanup"],
            ["move-completed", "--include-archives"],
            ["move-completed", "--inc", "/a", "--comp", "/b"],
        )
        for argv in cases:
            with self.subTest(argv=argv), patch.object(cli.config, "load_settings") as settings, \
                 patch.object(cli, "JDClient") as client, patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(argv)
                self.assertEqual(caught.exception.code, 2)
                settings.assert_not_called()
                client.assert_not_called()

    def test_configure_sets_default_folder_cleanup_enables_es_and_preserves_user_scripts(self):
        user_script = {
            "id": 999,
            "name": "User Custom Script",
            "enabled": True,
            "eventTrigger": "INTERVAL",
            "script": "log('hello');",
        }
        device = FakeConfigDevice(
            default_folder="/old/downloads",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=True,
            es_enabled=False,
            scripts=[user_script],
        )

        buf = io.StringIO()
        cli.cmd_move_completed(
            device,
            arguments.parse_args([
                "move-completed",
                "--incomplete", "/downloads/incomplete",
                "--completed", "/downloads/complete",
            ]),
            console=Console(file=buf, width=160),
        )

        output = buf.getvalue()
        self.assertIn("CONFIGURED", output)
        self.assertIn("/downloads/incomplete", output)
        self.assertIn("/downloads/complete", output)
        self.assertIn("NEVER", output)
        self.assertIn("ENABLED", output)

        # Verify persisted state in FakeConfigDevice
        self.assertEqual(device.general[0]["value"], "/downloads/incomplete")
        self.assertEqual(device.general[1]["value"], "NEVER")
        self.assertTrue(device.eventscripter[0]["value"])
        scripts = device.eventscripter[1]["value"]
        self.assertEqual(len(scripts), 2)
        self.assertEqual(scripts[0], user_script)
        managed = scripts[1]
        self.assertEqual(managed["name"], move_completed.MANAGED_SCRIPT_NAME)
        self.assertEqual(managed["eventTrigger"], "ON_PACKAGE_FINISHED")
        self.assertTrue(managed["enabled"])
        self.assertIn('callAPI("downloadsV2", "setDownloadDirectory"', managed["script"])

        # Inspecting status reads back the configured paths accurately.
        status = move_completed.get_move_completed_status(device)
        self.assertTrue(status["configured"])
        self.assertEqual(status["incompleteDirectory"], "/downloads/incomplete")
        self.assertEqual(status["completedDirectory"], "/downloads/complete")
        self.assertFalse(status["includeArchives"])
        self.assertEqual(status["defaultDownloadFolder"], "/downloads/incomplete")
        self.assertEqual(status["cleanupAfterDownload"], "NEVER")
        self.assertTrue(status["eventScripterInstalled"])
        self.assertTrue(status["eventScripterEnabled"])

    def test_configure_is_idempotent_and_preserves_existing_managed_script_id(self):
        existing_managed = {
            "id": 1700000000001,
            "name": move_completed.MANAGED_SCRIPT_NAME,
            "enabled": True,
            "eventTrigger": "ON_PACKAGE_FINISHED",
            "script": move_completed.build_event_script("/old/inc", "/old/comp"),
        }
        device = FakeConfigDevice(
            default_folder="/old/inc",
            cleanup_action="NEVER",
            es_installed=True,
            es_enabled=True,
            scripts=[existing_managed],
        )

        result = move_completed.configure_move_completed(
            device,
            "/new/inc",
            "/new/comp",
            include_archives=True,
        )
        self.assertTrue(result["includeArchives"])
        scripts = device.eventscripter[1]["value"]
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0]["id"], 1700000000001)
        parsed = move_completed.parse_managed_script_config(scripts[0]["script"])
        self.assertEqual(parsed, {
            "incomplete": "/new/inc",
            "completed": "/new/comp",
            "includeArchives": True,
        })

    def test_keep_default_and_keep_cleanup_do_not_modify_general_settings(self):
        device = FakeConfigDevice(
            default_folder="/existing/default",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=True,
            es_enabled=True,
            scripts=[],
        )

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_move_completed(
                device,
                arguments.parse_args([
                    "move-completed",
                    "--incomplete", "/downloads/incomplete",
                    "--completed", "/downloads/complete",
                    "--keep-default",
                    "--keep-cleanup",
                    "--json",
                ]),
            )

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["action"], "configured")
        self.assertFalse(payload["defaultDownloadFolderUpdated"])
        self.assertFalse(payload["cleanupAfterDownloadUpdated"])
        self.assertEqual(payload["defaultDownloadFolder"], "/existing/default")
        self.assertEqual(payload["cleanupAfterDownload"], "ON_PACKAGE_READY")
        self.assertEqual(device.general[0]["value"], "/existing/default")
        self.assertEqual(device.general[1]["value"], "ON_PACKAGE_READY")

        set_calls = [params for ep, params in device.requests if ep == "/config/set"]
        self.assertEqual(len(set_calls), 1)
        self.assertEqual(set_calls[0][2], "Scripts")

    def test_missing_event_scripter_fails_before_mutating_any_setting(self):
        device = FakeConfigDevice(
            default_folder="/original/downloads",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=False,
        )
        with self.assertRaises(ServiceError) as ctx:
            move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/comp")
        self.assertIn("Event Scripter", str(ctx.exception))
        set_calls = [params for ep, params in device.requests if ep == "/config/set"]
        self.assertEqual(set_calls, [])
        self.assertEqual(device.general[0]["value"], "/original/downloads")

    def test_disable_removes_only_managed_script_and_is_idempotent(self):
        user_script = {"id": 42, "name": "Keep Me", "enabled": True, "script": "// user"}
        managed_script = {
            "id": 43,
            "name": move_completed.MANAGED_SCRIPT_NAME,
            "enabled": True,
            "script": move_completed.build_event_script("/downloads/inc", "/downloads/comp"),
        }
        device = FakeConfigDevice(
            es_installed=True,
            es_enabled=True,
            scripts=[user_script, managed_script],
        )

        buf = io.StringIO()
        cli.cmd_move_completed(
            device,
            arguments.parse_args(["move-completed", "--disable"]),
            console=Console(file=buf, width=160),
        )
        self.assertIn("DISABLED (removed 1 managed script)", buf.getvalue())
        self.assertEqual(device.eventscripter[1]["value"], [user_script])

        # Second disable performs no /config/set write.
        device.requests.clear()
        result = move_completed.disable_move_completed(device)
        self.assertEqual(result["removedScripts"], 0)
        set_calls = [params for ep, params in device.requests if ep == "/config/set"]
        self.assertEqual(set_calls, [])

    def test_status_view_sanitizes_control_characters_and_supports_json(self):
        device = FakeConfigDevice(
            default_folder="/downloads/\x1b[31minc",
            cleanup_action="NEVER",
            es_installed=False,
        )
        buf = io.StringIO()
        cli.cmd_move_completed(
            device,
            arguments.parse_args(["move-completed"]),
            console=Console(file=buf, width=160),
        )
        text = buf.getvalue()
        self.assertIn("NOT CONFIGURED", text)
        self.assertIn("NOT INSTALLED", text)
        self.assertNotIn("\x1b", text)

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.cmd_move_completed(device, arguments.parse_args(["move-completed", "--json"]))
        parsed = json.loads(stdout.getvalue())
        self.assertFalse(parsed["configured"])
        self.assertFalse(parsed["eventScripterInstalled"])

    def test_windows_and_nested_paths_are_safely_escaped_in_generated_js(self):
        script = move_completed.build_event_script(
            r"C:\Downloads\Incomplete",
            r'C:\Downloads\Incomplete\Done "quoted"',
        )
        self.assertIn(move_completed.MANAGED_SCRIPT_MARKER, script)
        parsed = move_completed.parse_managed_script_config(script)
        self.assertEqual(parsed["incomplete"], r"C:\Downloads\Incomplete")
        self.assertEqual(parsed["completed"], r'C:\Downloads\Incomplete\Done "quoted"')
        self.assertIn(r'var incompleteDir = "C:\\Downloads\\Incomplete";', script)
        self.assertIn(r'var completedDir = "C:\\Downloads\\Incomplete\\Done \"quoted\"";', script)

    def test_config_set_rejection_raises_service_error(self):
        device = FakeConfigDevice(es_installed=True, es_enabled=True, reject_key="Scripts")
        with self.assertRaises(ServiceError) as ctx:
            move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/comp")
        self.assertIn("did not accept", str(ctx.exception))

    def test_cli_main_dispatches_move_completed(self):
        client = MagicMock()
        device = FakeConfigDevice(es_installed=True, es_enabled=True)
        client.connect.return_value = device
        buf = io.StringIO()
        with patch.object(cli.config, "load_settings"), patch.object(cli, "JDClient", return_value=client):
            cli.main(
                ["move-completed", "--incomplete", "/dl/inc", "--completed", "/dl/comp"],
                console=Console(file=buf, width=160),
            )
        self.assertIn("CONFIGURED", buf.getvalue())

    @unittest.skipUnless(shutil.which("node"), "node is required to execute generated Event Scripter JS")
    def test_generated_js_behavior_across_posix_nested_direct_archive_and_windows_cases(self):
        def run_js(incomplete, completed, *, include_archives=False, folder, links, existing, uuid=12345):
            js = move_completed.build_event_script(incomplete, completed, include_archives=include_archives)
            harness = (
                "const calls = [];\n"
                "const moved = [];\n"
                f"const existing = new Set({json.dumps(list(existing))});\n"
                f"const linkSpecs = {json.dumps(links)};\n"
                "global.package = {\n"
                "  isFinished: () => true,\n"
                "  getDownloadLinks: () => linkSpecs.map((spec) => ({\n"
                "    getArchive: () => spec.archive ? {} : null,\n"
                "    getDownloadPath: () => spec.path,\n"
                "  })),\n"
                f"  getDownloadFolder: () => {json.dumps(folder)},\n"
                f"  getUUID: () => {uuid},\n"
                "};\n"
                "global.getPath = (p) => ({\n"
                "  exists: () => existing.has(p),\n"
                "  mkdirs: () => { existing.add(p); return true; },\n"
                "  moveTo: (dest) => { moved.push([p, dest]); return true; },\n"
                "  getName: () => String(p).split(/[\\\\/]/).pop(),\n"
                "});\n"
                "global.callAPI = (...args) => { calls.push(args); return true; };\n"
                + js
                + "\nconsole.log(JSON.stringify({moved, calls}));\n"
            )
            res = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True)
            return json.loads(res.stdout)

        # 1. Standard POSIX package subdirectory move
        out = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete/MyPkg",
            links=[{"path": "/dl/incomplete/MyPkg/a.bin", "archive": False}],
            existing=["/dl/incomplete/MyPkg"],
        )
        self.assertEqual(out["moved"], [["/dl/incomplete/MyPkg", "/dl/complete"]])
        self.assertEqual(out["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/complete/MyPkg", [12345]]])

        # 2. Nested completed directory (/dl -> /dl/completed) skips packages already inside /dl/completed
        out_nested_skip = run_js(
            "/dl", "/dl/completed",
            folder="/dl/completed/MyPkg",
            links=[{"path": "/dl/completed/MyPkg/a.bin", "archive": False}],
            existing=["/dl/completed/MyPkg"],
        )
        self.assertEqual(out_nested_skip["moved"], [])
        self.assertEqual(out_nested_skip["calls"], [])

        # 3. Direct files in incomplete directory move per-link and update directory to completed
        out_direct = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete",
            links=[{"path": "/dl/incomplete/file1.bin", "archive": False}],
            existing=["/dl/incomplete/file1.bin"],
        )
        self.assertEqual(out_direct["moved"], [["/dl/incomplete/file1.bin", "/dl/complete"]])
        self.assertEqual(out_direct["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/complete", [12345]]])

        # 4. Package outside incomplete directory is untouched
        out_outside = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/other/MyPkg",
            links=[{"path": "/other/MyPkg/a.bin", "archive": False}],
            existing=["/other/MyPkg"],
        )
        self.assertEqual(out_outside["moved"], [])
        self.assertEqual(out_outside["calls"], [])

        # 5. Archive package is skipped unless include_archives=True
        out_archive_skip = run_js(
            "/dl/incomplete", "/dl/complete",
            include_archives=False,
            folder="/dl/incomplete/ArcPkg",
            links=[{"path": "/dl/incomplete/ArcPkg/a.zip", "archive": True}],
            existing=["/dl/incomplete/ArcPkg"],
        )
        self.assertEqual(out_archive_skip["moved"], [])

        # 6. Windows nested subdirectory move preserves backslash separator
        out_win = run_js(
            r"C:\Downloads\Incomplete", r"C:\Downloads\Complete",
            folder=r"C:\Downloads\Incomplete\Sub\Pkg",
            links=[{"path": r"C:\Downloads\Incomplete\Sub\Pkg\a.bin", "archive": False}],
            existing=[r"C:\Downloads\Incomplete\Sub\Pkg"],
        )
        self.assertEqual(out_win["moved"], [[r"C:\Downloads\Incomplete\Sub\Pkg", r"C:\Downloads\Complete\Sub"]])
        self.assertEqual(out_win["calls"], [["downloadsV2", "setDownloadDirectory", r"C:\Downloads\Complete\Sub\Pkg", [12345]]])


if __name__ == "__main__":
    unittest.main()
