"""Tests for jd move-completed argument parsing, config API updates, and script generation."""

import io
import json
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import arguments, cli, move_completed, services
from jdsh.errors import ServiceError


class FakeConfigDevice:
    CLASS_ID = "org.jdownloader.extensions.eventscripter.EventScripterExtension"

    def __init__(
        self,
        *,
        default_folder="/downloads",
        cleanup_action="ON_PACKAGE_READY",
        es_installed=True,
        es_enabled=False,
        scripts=None,
        reject_key=None,
        es_has_enabled_key=True,
        ext_enabled=None,
        general_storage="cfg/org.jdownloader.settings.GeneralSettings",
        es_storage="cfg/org.jdownloader.extensions.eventscripter.EventScripterExtension",
    ):
        self.requests = []
        self.reject_key = reject_key
        self.ext_enabled = ext_enabled
        self.general = [
            {
                "interfaceName": move_completed.GENERAL_SETTINGS_INTERFACE,
                "storage": general_storage,
                "key": "DefaultDownloadFolder",
                "value": default_folder,
            },
            {
                "interfaceName": move_completed.GENERAL_SETTINGS_INTERFACE,
                "storage": general_storage,
                "key": "CleanupAfterDownloadAction",
                "value": cleanup_action,
            },
        ]
        if es_installed:
            self.eventscripter = [
                {
                    "interfaceName": move_completed.EVENT_SCRIPTER_INTERFACE,
                    "storage": es_storage,
                    "key": "Enabled",
                    "value": es_enabled,
                },
                {
                    "interfaceName": move_completed.EVENT_SCRIPTER_INTERFACE,
                    "storage": es_storage,
                    "key": "Scripts",
                    "value": [] if scripts is None else list(scripts),
                },
            ]
        else:
            self.eventscripter = []
        if not es_has_enabled_key:
            self.eventscripter = [e for e in self.eventscripter if e["key"] != "Enabled"]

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
        if endpoint.startswith("/extensions/") and self.ext_enabled is None:
            raise ServiceError("extensions API unavailable")
        if endpoint == "/extensions/list":
            return [{"id": self.CLASS_ID}]
        if endpoint == "/extensions/isEnabled":
            return self.ext_enabled if params == [self.CLASS_ID] else False
        if endpoint == "/extensions/isInstalled":
            return True
        if endpoint == "/extensions/setEnabled":
            if params[0] != self.CLASS_ID:
                raise ServiceError("unknown extension")
            self.ext_enabled = bool(params[1])
            return None
        raise AssertionError(f"Unexpected endpoint: {endpoint}")


class ExtensionApiFallbackTests(unittest.TestCase):
    """Builds that expose no Enabled config key must use /extensions/*."""

    def test_status_reads_enabled_from_extensions_api(self):
        device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=False)
        status = move_completed.get_move_completed_status(device)
        self.assertIs(status["eventScripterEnabled"], False)

    def test_configure_wraps_enable_failure_after_settings_are_applied(self):
        device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=None)
        with self.assertRaises(ServiceError) as caught:
            move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/done")
        message = str(caught.exception)
        self.assertIn("settings were applied", message)
        self.assertIn("jd extensions enable eventscripter", message)

    def test_disable_reads_enabled_from_extensions_api(self):
        # None means the extensions API fails; disable must still succeed.
        for state in (True, False, None):
            with self.subTest(ext_enabled=state):
                device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=state)
                payload = move_completed.disable_move_completed(device)
                self.assertIs(payload["eventScripterEnabled"], state)

    def test_status_is_unknown_when_extensions_api_fails(self):
        device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=None)
        status = move_completed.get_move_completed_status(device)
        self.assertIsNone(status["eventScripterEnabled"])

    def test_configure_enables_disabled_extension_through_extensions_api(self):
        device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=False)
        payload = move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/done")
        self.assertTrue(device.ext_enabled)
        self.assertIs(payload["eventScripterEnabled"], True)
        self.assertTrue(payload["restartRecommended"])

    def test_configure_leaves_enabled_extension_alone(self):
        device = FakeConfigDevice(es_has_enabled_key=False, ext_enabled=True)
        payload = move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/done")
        self.assertNotIn("/extensions/setEnabled", [path for path, _ in device.requests])
        self.assertFalse(payload["restartRecommended"])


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
            ["move-completed", "--incomplete", "/", "--completed", "/downloads/complete"],
            ["move-completed", "--incomplete", "/downloads/inc", "--completed", "/"],
            ["move-completed", "--incomplete", r"C:\\", "--completed", r"C:\Downloads\comp"],
            ["move-completed", "--incomplete", "/downloads/done/inc", "--completed", "/downloads/done"],
            ["move-completed", "--incomplete", "/downloads", "--completed", "/downloads/done"],
            ["move-completed", "--incomplete", "/downloads/../inc", "--completed", "/downloads/done"],
            ["move-completed", "--incomplete", "/downloads/inc", "--completed", "/downloads/../done"],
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
        same_name_user_script = {
            "id": 1000,
            "name": move_completed.MANAGED_SCRIPT_NAME,
            "enabled": True,
            "eventTrigger": "ON_PACKAGE_FINISHED",
            "script": "// user script without jdsh marker",
        }
        device = FakeConfigDevice(
            default_folder="/old/downloads",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=True,
            es_enabled=False,
            scripts=[user_script, same_name_user_script],
        )

        buf = io.StringIO()
        cli.cmd_move_completed(
            device,
            arguments.parse_args([
                "move-completed",
                "--incomplete", "/downloads//incomplete/",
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
        self.assertIn("restart JDownloader", output)

        # Verify persisted state in FakeConfigDevice (duplicate slashes normalized)
        self.assertEqual(device.general[0]["value"], "/downloads/incomplete")
        self.assertEqual(device.general[1]["value"], "NEVER")
        self.assertTrue(device.eventscripter[0]["value"])
        scripts = device.eventscripter[1]["value"]
        self.assertEqual(len(scripts), 3)
        self.assertEqual(scripts[0], user_script)
        self.assertEqual(scripts[1], same_name_user_script)
        managed = scripts[2]
        self.assertEqual(managed["name"], move_completed.MANAGED_SCRIPT_NAME)
        self.assertEqual(managed["eventTrigger"], "ON_PACKAGE_FINISHED")
        self.assertTrue(managed["enabled"])
        self.assertIn('callAPI("downloadsV2", "setDownloadDirectory"', managed["script"])

        # Inspecting status reads back the configured paths accurately.
        status = move_completed.get_move_completed_status(device)
        self.assertTrue(status["configured"])
        self.assertIsNone(status["inactiveReason"])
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
        self.assertFalse(result["restartRecommended"])
        scripts = device.eventscripter[1]["value"]
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0]["id"], 1700000000001)
        parsed = move_completed.parse_managed_script_config(scripts[0]["script"])
        self.assertEqual(parsed, {
            "incomplete": "/new/inc",
            "completed": "/new/comp",
            "includeArchives": True,
            "afterExtraction": False,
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

    def test_scripts_set_rejection_does_not_modify_general_settings_and_late_failure_rolls_back(self):
        # 1. Rejection on Scripts leaves GeneralSettings and Enabled completely untouched.
        device1 = FakeConfigDevice(
            default_folder="/original/downloads",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=True,
            es_enabled=False,
            reject_key="Scripts",
        )
        with self.assertRaises(ServiceError) as ctx:
            move_completed.configure_move_completed(device1, "/downloads/inc", "/downloads/comp")
        self.assertIn("did not accept", str(ctx.exception))
        self.assertEqual(device1.general[0]["value"], "/original/downloads")
        self.assertEqual(device1.general[1]["value"], "ON_PACKAGE_READY")
        self.assertFalse(device1.eventscripter[0]["value"])
        self.assertEqual(device1.eventscripter[1]["value"], [])

        # 2. Rejection on DefaultDownloadFolder rolls back Scripts, Enabled, and CleanupAfterDownloadAction.
        user_script = {"id": 7, "name": "User", "enabled": True, "script": "// user"}
        device2 = FakeConfigDevice(
            default_folder="/original/downloads",
            cleanup_action="ON_PACKAGE_READY",
            es_installed=True,
            es_enabled=False,
            scripts=[user_script],
            reject_key="DefaultDownloadFolder",
        )
        with self.assertRaises(ServiceError):
            move_completed.configure_move_completed(device2, "/downloads/inc", "/downloads/comp")
        self.assertEqual(device2.general[0]["value"], "/original/downloads")
        self.assertEqual(device2.general[1]["value"], "ON_PACKAGE_READY")
        self.assertFalse(device2.eventscripter[0]["value"])
        self.assertEqual(device2.eventscripter[1]["value"], [user_script])

    def test_none_storage_sends_json_null_not_string_null(self):
        device = FakeConfigDevice(
            es_installed=True,
            es_enabled=True,
            general_storage=None,
            es_storage=None,
        )
        move_completed.configure_move_completed(device, "/downloads/inc", "/downloads/comp")
        set_calls = [params for ep, params in device.requests if ep == "/config/set"]
        self.assertTrue(set_calls)
        for _iface, storage_param, _key, _value in set_calls:
            self.assertIsNone(storage_param)

    def test_status_reports_inactive_when_event_scripter_disabled_or_trigger_mismatched(self):
        managed = {
            "id": 10,
            "name": move_completed.MANAGED_SCRIPT_NAME,
            "enabled": True,
            "eventTrigger": "ON_PACKAGE_FINISHED",
            "script": move_completed.build_event_script("/dl/inc", "/dl/comp"),
        }
        device_disabled_es = FakeConfigDevice(es_installed=True, es_enabled=False, scripts=[managed])
        status = move_completed.get_move_completed_status(device_disabled_es)
        self.assertFalse(status["configured"])
        self.assertIn("Event Scripter extension is disabled", status["inactiveReason"])
        buf = io.StringIO()
        cli.cmd_move_completed(device_disabled_es, arguments.parse_args(["move-completed"]), console=Console(file=buf, width=160))
        self.assertIn("INACTIVE (Event Scripter extension is disabled)", buf.getvalue())

        wrong_trigger = dict(managed, eventTrigger="INTERVAL")
        device_wrong_trigger = FakeConfigDevice(es_installed=True, es_enabled=True, scripts=[wrong_trigger])
        status2 = move_completed.get_move_completed_status(device_wrong_trigger)
        self.assertFalse(status2["configured"])
        self.assertIn("unexpected eventTrigger", status2["inactiveReason"])

    def test_disable_removes_only_marked_script_and_notes_general_settings_unchanged(self):
        user_script = {"id": 42, "name": move_completed.MANAGED_SCRIPT_NAME, "enabled": True, "script": "// user"}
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
        text = buf.getvalue()
        self.assertIn("DISABLED (removed 1 managed script)", text)
        self.assertIn("DefaultDownloadFolder and CleanupAfterDownloadAction were left unchanged", text)
        self.assertEqual(device.eventscripter[1]["value"], [user_script])

        # Second disable performs no /config/set write.
        device.requests.clear()
        result = move_completed.disable_move_completed(device)
        self.assertEqual(result["removedScripts"], 0)
        self.assertTrue(result["generalSettingsUnchanged"])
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

    def test_windows_paths_are_safely_escaped_in_generated_js(self):
        script = move_completed.build_event_script(
            r"C:\Downloads\Incomplete",
            r'C:\Downloads\Done "quoted"',
        )
        self.assertIn(move_completed.MANAGED_SCRIPT_MARKER, script)
        parsed = move_completed.parse_managed_script_config(script)
        self.assertEqual(parsed["incomplete"], r"C:\Downloads\Incomplete")
        self.assertEqual(parsed["completed"], r'C:\Downloads\Done "quoted"')
        self.assertIn(r'var incompleteDir = "C:\\Downloads\\Incomplete";', script)
        self.assertIn(r'var completedDir = "C:\\Downloads\\Done \"quoted\"";', script)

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
    def test_generated_js_behavior_across_edge_cases_and_matches_set_download_directory_signature(self):
        def run_js(
            incomplete,
            completed,
            *,
            initial_comment="user note",
            api_fails=False,
            include_archives=False,
            folder,
            links,
            existing,
            folder_children=None,
            fail_move_for=(),
            uuid=12345,
        ):
            js = move_completed.build_event_script(incomplete, completed, include_archives=include_archives)
            harness = (
                "const calls = [];\n"
                "const moved = [];\n"
                "const deleted = [];\n"
                f"const existing = new Set({json.dumps(list(existing))});\n"
                f"const failMoveFor = new Set({json.dumps(list(fail_move_for))});\n"
                f"const folderChildren = {json.dumps(folder_children or {})};\n"
                f"const linkSpecs = {json.dumps(links)};\n"
                "const logs = [];\n"
                f"let comment = {json.dumps(initial_comment)};\n"
                "global.log = (message) => logs.push(message);\n"
                "global.package = {\n"
                "  isFinished: () => true,\n"
                "  getComment: () => comment,\n"
                "  setComment: (value) => { comment = value; },\n"
                "  getDownloadLinks: () => linkSpecs.map((spec) => ({\n"
                "    isFinished: () => spec.finished !== false,\n"
                "    getArchive: () => spec.archive ? {} : null,\n"
                "    getDownloadPath: () => spec.path,\n"
                "  })),\n"
                f"  getDownloadFolder: () => {json.dumps(folder)},\n"
                f"  getUUID: () => {uuid},\n"
                "};\n"
                "global.getPath = (p) => ({\n"
                "  exists: () => existing.has(p),\n"
                "  mkdirs: () => { existing.add(p); return true; },\n"
                "  moveTo: (dest) => {\n"
                "    if (failMoveFor.has(p)) return false;\n"
                "    moved.push([p, dest]);\n"
                "    existing.delete(p);\n"
                "    return true;\n"
                "  },\n"
                "  getName: () => String(p).split(/[\\\\/]/).pop(),\n"
                "  getChildren: () => folderChildren[p] || [],\n"
                "  delete: () => { deleted.push(p); existing.delete(p); return true; },\n"
                "});\n"
                f"global.callAPI = (...args) => {{ if ({json.dumps(api_fails)}) throw new Error('down'); calls.push(args); return true; }};\n"
                + js
                + "\nconsole.log(JSON.stringify({moved, deleted, calls, logs, comment}));\n"
            )
            res = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True)
            return json.loads(res.stdout)

        # 1. Standard POSIX package subdirectory move: moves finished link files, deletes empty source dir,
        # and calls downloadsV2/setDownloadDirectory with the exact same arg order as jd directory.
        out = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete/MyPkg",
            links=[{"path": "/dl/incomplete/MyPkg/a.bin"}],
            existing=["/dl/incomplete/MyPkg", "/dl/incomplete/MyPkg/a.bin"],
            folder_children={"/dl/incomplete/MyPkg": []},
        )
        self.assertEqual(out["moved"], [["/dl/incomplete/MyPkg/a.bin", "/dl/complete/MyPkg"]])
        self.assertEqual(out["deleted"], ["/dl/incomplete/MyPkg"])
        self.assertEqual(out["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/complete/MyPkg", [12345]]])

        # Verify argument ordering matches existing services.set_download_directory
        rec_device = MagicMock()
        services.set_download_directory(rec_device, "/dl/complete/MyPkg", [12345])
        rec_device.action.assert_called_once_with("/downloadsV2/setDownloadDirectory", ["/dl/complete/MyPkg", [12345]])

        # 2. Shared folder with another package's in-progress .part file: only finished package's file moves,
        # and shared folder is NOT deleted.
        out_shared = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete/Shared",
            links=[
                {"path": "/dl/incomplete/Shared/pkg1.bin", "finished": True},
                {"path": "/dl/incomplete/Shared/disabled.bin", "finished": False},
            ],
            existing=[
                "/dl/incomplete/Shared",
                "/dl/incomplete/Shared/pkg1.bin",
                "/dl/incomplete/Shared/disabled.bin",
                "/dl/incomplete/Shared/other.part",
            ],
            folder_children={"/dl/incomplete/Shared": ["disabled.bin", "other.part"]},
        )
        self.assertEqual(out_shared["moved"], [["/dl/incomplete/Shared/pkg1.bin", "/dl/complete/Shared"]])
        self.assertEqual(out_shared["deleted"], [])
        self.assertEqual(out_shared["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/complete/Shared", [12345]]])

        # 3. Direct files in incomplete directory: partial conflict aborts entire package (no split state).
        out_conflict = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete",
            links=[
                {"path": "/dl/incomplete/file1.bin"},
                {"path": "/dl/incomplete/file2.bin"},
            ],
            existing=[
                "/dl/incomplete/file1.bin",
                "/dl/incomplete/file2.bin",
                "/dl/complete/file2.bin",
            ],
        )
        self.assertEqual(out_conflict["moved"], [])
        self.assertEqual(out_conflict["calls"], [])

        # 4. Mid-move failure does NOT call setDownloadDirectory.
        out_fail = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete",
            links=[
                {"path": "/dl/incomplete/file1.bin"},
                {"path": "/dl/incomplete/file2.bin"},
            ],
            existing=["/dl/incomplete/file1.bin", "/dl/incomplete/file2.bin"],
            fail_move_for=["/dl/incomplete/file2.bin"],
        )
        self.assertEqual(out_fail["moved"], [
            ["/dl/incomplete/file1.bin", "/dl/complete"],
            ["/dl/complete/file1.bin", "/dl/incomplete"],
        ])
        self.assertEqual(out_fail["calls"], [])
        self.assertIn("no files were moved", out_fail["logs"][0])
        self.assertTrue(out_fail["comment"].startswith("user note\n[jdsh] move-completed: "))

        out_stranded = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete",
            links=[{"path": "/dl/incomplete/file1.bin"}, {"path": "/dl/incomplete/file2.bin"}],
            existing=["/dl/incomplete/file1.bin", "/dl/incomplete/file2.bin"],
            fail_move_for=["/dl/incomplete/file2.bin", "/dl/complete/file1.bin"],
        )
        self.assertIn("files left in the destination: /dl/complete/file1.bin", out_stranded["comment"])
        self.assertEqual(out["comment"], "user note")

        kept = "first\n\n[jdsh] mine\n"
        out_blank = run_js(
            "/dl/incomplete", "/dl/complete", initial_comment=kept,
            folder="/dl/incomplete/P", links=[{"path": "/dl/incomplete/P/a"}],
            existing=["/dl/incomplete/P/a"],
        )
        self.assertEqual(out_blank["comment"], kept)

        out_api = run_js(
            "/dl/incomplete", "/dl/complete", api_fails=True,
            folder="/dl/incomplete/P", links=[{"path": "/dl/incomplete/P/a"}],
            existing=["/dl/incomplete/P/a"],
        )
        self.assertIn("could not update the package folder", out_api["comment"])
        self.assertEqual(out["logs"], [])
        self.assertIn("destination already exists", out_conflict["comment"])

        # 5. Path traversal segment in srcRaw is rejected safely.
        out_traversal = run_js(
            "/dl/incomplete", "/dl/complete",
            folder="/dl/incomplete/../evil",
            links=[{"path": "/dl/incomplete/../evil/a.bin"}],
            existing=["/dl/incomplete/../evil/a.bin"],
        )
        self.assertEqual(out_traversal["moved"], [])
        self.assertEqual(out_traversal["calls"], [])

        # 6. Archive package skipped when include_archives=False, moved when include_archives=True.
        out_arc_skip = run_js(
            "/dl/incomplete", "/dl/complete",
            include_archives=False,
            folder="/dl/incomplete/ArcPkg",
            links=[{"path": "/dl/incomplete/ArcPkg/a.zip", "archive": True}],
            existing=["/dl/incomplete/ArcPkg", "/dl/incomplete/ArcPkg/a.zip"],
        )
        self.assertEqual(out_arc_skip["moved"], [])

        out_arc_move = run_js(
            "/dl/incomplete", "/dl/complete",
            include_archives=True,
            folder="/dl/incomplete/ArcPkg",
            links=[{"path": "/dl/incomplete/ArcPkg/a.zip", "archive": True}],
            existing=["/dl/incomplete/ArcPkg", "/dl/incomplete/ArcPkg/a.zip"],
            folder_children={"/dl/incomplete/ArcPkg": []},
        )
        self.assertEqual(out_arc_move["moved"], [["/dl/incomplete/ArcPkg/a.zip", "/dl/complete/ArcPkg"]])
        self.assertEqual(out_arc_move["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/complete/ArcPkg", [12345]]])

        # 7. Windows nested subdirectory move preserves backslash separator.
        out_win = run_js(
            r"C:\Downloads\Incomplete", r"C:\Downloads\Complete",
            folder=r"C:\Downloads\Incomplete\Sub\Pkg",
            links=[{"path": r"C:\Downloads\Incomplete\Sub\Pkg\a.bin"}],
            existing=[r"C:\Downloads\Incomplete\Sub\Pkg", r"C:\Downloads\Incomplete\Sub\Pkg\a.bin"],
            folder_children={r"C:\Downloads\Incomplete\Sub\Pkg": []},
        )
        self.assertEqual(out_win["moved"], [[r"C:\Downloads\Incomplete\Sub\Pkg\a.bin", r"C:\Downloads\Complete\Sub\Pkg"]])
        self.assertEqual(out_win["deleted"], [r"C:\Downloads\Incomplete\Sub\Pkg"])
        self.assertEqual(out_win["calls"], [["downloadsV2", "setDownloadDirectory", r"C:\Downloads\Complete\Sub\Pkg", [12345]]])


if __name__ == "__main__":
    unittest.main()
