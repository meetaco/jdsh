"""Tests for jd extensions status/install."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from rich.console import Console

from jdsh import arguments, cli, extensions
from jdsh.errors import ServiceError


class FakeDevice:
    def __init__(self, *, installed=False, install_result=True, installed_result=None, restart_error=None):
        self.restart_error = restart_error
        self.installed = installed
        self.install_result = install_result
        self.installed_result = installed if installed_result is None else installed_result
        self.requests = []

    def action(self, path, params=None):
        self.requests.append((path, params))
        if path == "/extensions/isInstalled":
            return self.installed_result
        if path == "/extensions/isEnabled":
            return True
        if path == "/extensions/install":
            return self.install_result
        if path == "/update/restartAndUpdate":
            if self.restart_error is not None:
                raise self.restart_error
            return ""
        raise AssertionError(f"unexpected API call: {path}")

    def paths(self):
        return [path for path, _ in self.requests]


class ExtensionIdTests(unittest.TestCase):
    def test_accepts_plain_ids(self):
        for value in ("eventscripter", "folderwatch", " eventscripter ", "a.b_c-d"):
            with self.subTest(value=value):
                self.assertEqual(extensions.extension_id(value), value.strip())

    def test_rejects_ids_that_are_not_plain_names(self):
        for value in ("", "  ", '["eventscripter"]', "a b", "a/b", "../x", "-x", "x" * 65, None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                extensions.extension_id(value)


class ExtensionServiceTests(unittest.TestCase):
    def test_status_reports_installed_flag(self):
        for installed in (True, False):
            with self.subTest(installed=installed):
                device = FakeDevice(installed=installed)
                self.assertEqual(
                    extensions.get_extension_status(device, "eventscripter"),
                    {"id": "eventscripter", "installed": installed},
                )
                self.assertEqual(device.requests, [("/extensions/isInstalled", ["eventscripter"])])

    def test_status_rejects_non_boolean_response(self):
        device = FakeDevice(installed_result="yes")
        with self.assertRaises(ServiceError):
            extensions.get_extension_status(device, "eventscripter")

    def test_install_requests_extension_with_plain_string_id(self):
        device = FakeDevice(installed=False)
        payload = extensions.install_extension(device, "eventscripter")
        self.assertEqual(payload["action"], "requested")
        self.assertTrue(payload["restartRequired"])
        self.assertEqual(
            device.requests,
            [("/extensions/isInstalled", ["eventscripter"]), ("/extensions/install", ["eventscripter"])],
        )

    def test_install_is_idempotent_when_already_installed(self):
        device = FakeDevice(installed=True)
        payload = extensions.install_extension(device, "eventscripter", restart=True)
        self.assertEqual(payload["action"], "already-installed")
        self.assertFalse(payload["restartRequired"])
        self.assertEqual(device.paths(), ["/extensions/isInstalled"])

    def test_install_with_restart_applies_update(self):
        device = FakeDevice(installed=False)
        payload = extensions.install_extension(device, "eventscripter", restart=True)
        self.assertEqual(payload["action"], "restarting")
        self.assertFalse(payload["restartRequired"])
        self.assertEqual(
            device.paths(),
            ["/extensions/isInstalled", "/extensions/install", "/update/restartAndUpdate"],
        )

    def test_restart_failure_reports_that_install_was_accepted(self):
        device = FakeDevice(installed=False, restart_error=ConnectionError("connection reset"))
        with self.assertRaises(ServiceError) as caught:
            extensions.install_extension(device, "eventscripter", restart=True)
        message = str(caught.exception)
        self.assertIn("was accepted", message)
        self.assertIn("connection reset", message)
        self.assertIn("jd extensions status eventscripter", message)
        self.assertIn("/extensions/install", device.paths())

    def test_service_functions_validate_and_normalize_ids(self):
        device = FakeDevice(installed=False)
        extensions.install_extension(device, " eventscripter ")
        self.assertEqual(device.requests[-1], ("/extensions/install", ["eventscripter"]))
        for call in (extensions.get_extension_status, extensions.install_extension):
            device = FakeDevice()
            with self.subTest(call=call.__name__), self.assertRaises(ValueError):
                call(device, '["eventscripter"]')
            self.assertEqual(device.requests, [])

    def test_rejected_install_does_not_restart(self):
        device = FakeDevice(installed=False, install_result=False)
        with self.assertRaises(ServiceError):
            extensions.install_extension(device, "eventscripter", restart=True)
        self.assertNotIn("/update/restartAndUpdate", device.paths())


class EnableExtensionTests(unittest.TestCase):
    class Device:
        def __init__(self, *, installed=True, enabled=False, stuck=False):
            self.installed, self.enabled, self.stuck = installed, enabled, stuck
            self.requests = []

        def action(self, path, params=None):
            self.requests.append((path, params))
            if path == "/extensions/isInstalled":
                return self.installed
            if path == "/extensions/isEnabled":
                return self.enabled
            if path == "/extensions/setEnabled":
                if not self.stuck:
                    self.enabled = params[1]
                return None
            raise AssertionError(path)

    def test_enable_sets_and_verifies(self):
        device = self.Device(enabled=False)
        payload = extensions.set_extension_enabled(device, "eventscripter", True)
        self.assertEqual(payload["action"], "enabled")
        self.assertIn(("/extensions/setEnabled", ["eventscripter", True]), device.requests)

    def test_enable_is_idempotent(self):
        device = self.Device(enabled=True)
        payload = extensions.set_extension_enabled(device, "eventscripter", True)
        self.assertEqual(payload["action"], "unchanged")
        self.assertNotIn("/extensions/setEnabled", [p for p, _ in device.requests])

    def test_enable_fails_when_state_does_not_change(self):
        with self.assertRaises(ServiceError):
            extensions.set_extension_enabled(self.Device(enabled=False, stuck=True), "eventscripter", True)

    def test_enable_requires_installed_extension(self):
        device = self.Device(installed=False)
        with self.assertRaises(ServiceError) as caught:
            extensions.set_extension_enabled(device, "eventscripter", True)
        self.assertIn("jd extensions install eventscripter", str(caught.exception))

    def test_parses_enable_and_disable(self):
        for action in ("enable", "disable"):
            args = arguments.parse_args(["extensions", action, "eventscripter"])
            self.assertEqual(args.action, action)


class ExtensionArgumentTests(unittest.TestCase):
    def parse(self, argv):
        return arguments.parse_args(argv)

    def assert_rejected(self, argv):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            self.parse(argv)
        self.assertEqual(caught.exception.code, 2)

    def test_parses_status_and_install(self):
        args = self.parse(["extensions", "status", "eventscripter"])
        self.assertEqual((args.action, args.id, args.restart), ("status", "eventscripter", False))
        args = self.parse(["extensions", "install", "eventscripter", "--restart", "--yes", "--json"])
        self.assertEqual((args.action, args.restart, args.yes, args.as_json), ("install", True, True, True))

    def test_restart_requires_yes(self):
        self.assert_rejected(["extensions", "install", "eventscripter", "--restart"])

    def test_yes_requires_restart(self):
        self.assert_rejected(["extensions", "install", "eventscripter", "--yes"])

    def test_restart_is_install_only(self):
        self.assert_rejected(["extensions", "status", "eventscripter", "--restart", "--yes"])

    def test_abbreviated_flags_are_rejected(self):
        self.assert_rejected(["extensions", "install", "eventscripter", "--rest", "--yes"])

    def test_rejects_unknown_action_and_bad_id(self):
        self.assert_rejected(["extensions", "remove", "eventscripter"])
        self.assert_rejected(["extensions", "install", '["eventscripter"]'])
        self.assert_rejected(["extensions", "install"])


class ExtensionCliTests(unittest.TestCase):
    def render(self, device, argv):
        buffer = io.StringIO()
        cli.cmd_extensions(device, arguments.parse_args(argv), console=Console(file=buffer, width=200))
        return buffer.getvalue()

    def test_status_text_output(self):
        not_installed = self.render(FakeDevice(installed=False), ["extensions", "status", "eventscripter"])
        self.assertIn("NOT INSTALLED", not_installed)
        installed = self.render(FakeDevice(installed=True), ["extensions", "status", "eventscripter"])
        self.assertIn("INSTALLED", installed)
        self.assertNotIn("NOT INSTALLED", installed)

    def test_status_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            cli.cmd_extensions(
                FakeDevice(installed=True),
                arguments.parse_args(["extensions", "status", "eventscripter", "--json"]),
            )
        self.assertEqual(json.loads(out.getvalue()), {"id": "eventscripter", "installed": True, "enabled": True})

    def test_restarting_output_and_json_contract(self):
        device = FakeDevice(installed=False)
        text = self.render(device, ["extensions", "install", "eventscripter", "--restart", "--yes"])
        self.assertIn("restarting", text)
        self.assertIn("jd extensions status eventscripter", text)
        out = io.StringIO()
        with redirect_stdout(out):
            cli.cmd_extensions(
                FakeDevice(installed=False),
                arguments.parse_args(["extensions", "install", "eventscripter", "--restart", "--yes", "--json"]),
            )
        self.assertEqual(json.loads(out.getvalue())["restartRequired"], False)

    def test_install_text_output_explains_next_step(self):
        text = self.render(FakeDevice(installed=False), ["extensions", "install", "eventscripter"])
        self.assertIn("INSTALL REQUESTED", text)
        self.assertIn("jd extensions install eventscripter --restart --yes", text)
        self.assertIn("jd extensions status eventscripter", text)
        self.assertNotIn(" ID ", text)

    def test_install_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            cli.cmd_extensions(
                FakeDevice(installed=False),
                arguments.parse_args(["extensions", "install", "eventscripter", "--json"]),
            )
        self.assertEqual(
            json.loads(out.getvalue()),
            {"id": "eventscripter", "installed": False, "action": "requested", "restartRequired": True},
        )


if __name__ == "__main__":
    unittest.main()
