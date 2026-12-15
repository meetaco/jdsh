"""Tests for jd extensions status/install."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from rich.console import Console

from jdsh import arguments, cli, extensions
from jdsh.errors import ServiceError


class FakeDevice:
    def __init__(self, *, installed=False, install_result=True, installed_result=None):
        self.installed = installed
        self.install_result = install_result
        self.installed_result = installed if installed_result is None else installed_result
        self.requests = []

    def action(self, path, params=None):
        self.requests.append((path, params))
        if path == "/extensions/isInstalled":
            return self.installed_result
        if path == "/extensions/install":
            return self.install_result
        if path == "/update/restartAndUpdate":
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
        self.assertEqual(
            device.paths(),
            ["/extensions/isInstalled", "/extensions/install", "/update/restartAndUpdate"],
        )

    def test_rejected_install_does_not_restart(self):
        device = FakeDevice(installed=False, install_result=False)
        with self.assertRaises(ServiceError):
            extensions.install_extension(device, "eventscripter", restart=True)
        self.assertNotIn("/update/restartAndUpdate", device.paths())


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
        self.assertIn("NOT INSTALLED", self.render(FakeDevice(installed=False), ["extensions", "status", "eventscripter"]))
        self.assertIn("INSTALLED", self.render(FakeDevice(installed=True), ["extensions", "status", "eventscripter"]))

    def test_install_text_output_explains_next_step(self):
        text = self.render(FakeDevice(installed=False), ["extensions", "install", "eventscripter"])
        self.assertIn("INSTALL REQUESTED", text)
        self.assertIn("--restart --yes", text)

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
