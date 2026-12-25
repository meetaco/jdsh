"""Speed limit, extraction queue and captcha commands."""

import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import arguments, captcha, cli, rendering, services, speed_limit
from jdsh.errors import ServiceError


def settings_device(limit=1024, enabled=False, state="RUNNING"):
    values = {speed_limit.LIMIT_KEY: limit, speed_limit.ENABLED_KEY: enabled}
    device = MagicMock()

    def action(path, params=()):
        if path == "/config/query":
            return [{"interfaceName": "general", "storage": None, "key": key, "value": value}
                    for key, value in values.items()]
        values[params[2]] = params[3]
        return True

    device.action.side_effect = action
    device.downloadcontroller.get_current_state.return_value = state
    return device


def output_of(render, payload):
    output = io.StringIO()
    render(payload, console=Console(file=output, width=120, color_system=None))
    return output.getvalue()


class SpeedLimitTests(unittest.TestCase):
    def test_accepted_spellings(self):
        for text, expected in (("off", "off"), ("OFF", "off"), ("100", 100), ("100b", 100),
                               ("500k", 512000), ("2M", 2097152), ("1.5MB/s", 1572864),
                               ("1GiB", 1073741824)):
            with self.subTest(text=text):
                self.assertEqual(speed_limit.speed_value(text), expected)

    def test_rejected_values_exit_before_connecting(self):
        for text in ("0", "-1", "fast", "2T", "3G", "1.M", "nan"):
            with self.subTest(text=text), patch("sys.stderr", new_callable=io.StringIO), \
                    self.assertRaises(SystemExit) as caught:
                arguments.parse_args(["limit", text])
            self.assertEqual(caught.exception.code, 2)

    def test_setting_writes_value_then_switch(self):
        device = settings_device()
        self.assertEqual(speed_limit.set_speed_limit(device, 2048),
                         {"enabled": True, "bytesPerSecond": 2048, "paused": False})
        self.assertEqual([c.args[1][2:] for c in device.action.call_args_list
                          if c.args[0] == "/config/set"],
                         [[speed_limit.LIMIT_KEY, 2048], [speed_limit.ENABLED_KEY, True]])

    def test_off_keeps_the_stored_value(self):
        device = settings_device(limit=4096, enabled=True)
        result = speed_limit.set_speed_limit(device, "off")
        self.assertEqual(result, {"enabled": False, "bytesPerSecond": 4096, "paused": False})
        self.assertIn("off (stored:", output_of(rendering.render_speed_limit, result))

    def test_paused_refuses_changes_and_flags_the_temporary_value(self):
        for value in (2048, "off"):
            device = settings_device(state="PAUSE")
            with self.assertRaisesRegex(ServiceError, "while paused"):
                speed_limit.set_speed_limit(device, value)
            self.assertNotIn("/config/set", [c.args[0] for c in device.action.call_args_list])
        shown = speed_limit.get_speed_limit(settings_device(state="PAUSE"))
        self.assertIn("temporary pause speed", output_of(rendering.render_speed_limit, shown))

    def test_huge_number_is_a_usage_error(self):
        with self.assertRaises(ValueError):
            speed_limit.speed_value("9" * 400)

    def test_unreadable_values_are_an_error(self):
        for limit, enabled in (("fast", True), (1024, None)):
            with self.assertRaises(ServiceError):
                speed_limit.get_speed_limit(settings_device(limit, enabled))

    def test_missing_settings_are_an_error(self):
        device = MagicMock()
        device.action.return_value = []
        with self.assertRaises(ServiceError):
            speed_limit.get_speed_limit(device)


class ExtractionTests(unittest.TestCase):
    def test_lists_queue_and_sanitizes_names(self):
        device = MagicMock()
        device.action.return_value = [{"controllerId": 7, "controllerStatus": "RUNNING",
                                       "type": "RAR_MULTI", "archiveName": "set\x1b[31m"}]
        output = output_of(rendering.render_extraction, services.extraction_queue(device))
        self.assertIn("RUNNING", output)
        self.assertNotIn("\x1b", output)
        device.action.assert_called_once_with("/extraction/getQueue", [])

    def test_empty_and_invalid_answers(self):
        self.assertIn("No archives", output_of(rendering.render_extraction, []))
        device = MagicMock()
        device.action.return_value = None
        with self.assertRaises(ServiceError):
            services.extraction_queue(device)


class CaptchaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "captcha.png"
        self.device = MagicMock()

    def answer(self, data):
        self.device.action.return_value = data

    def test_saves_image_without_replacing_a_file(self):
        self.answer("data:image/png;base64," + base64.b64encode(b"image").decode())
        self.assertEqual(captcha.save_captcha_image(self.device, 3, self.path), "image/png")
        self.assertEqual(self.path.read_bytes(), b"image")
        with self.assertRaisesRegex(ServiceError, "Cannot write"):
            captcha.save_captcha_image(self.device, 3, self.path)

    def test_non_image_and_damaged_data_write_nothing(self):
        for data in (None, "site-key", "data:text/html;base64,eA==", "data:image/png;base64,***",
                     "data:image/png;base64", "data:image/png;base64,",
                     "data:image/\x1b[2J;base64,eA=="):
            with self.subTest(data=data):
                self.answer(data)
                with self.assertRaises(ServiceError):
                    captcha.save_captcha_image(self.device, 3, self.path)
                self.assertFalse(self.path.exists())

    def test_wrapped_base64_is_accepted(self):
        self.answer("data:image/png;base64,aW1h\r\nZ2U=")
        captcha.save_captcha_image(self.device, 3, self.path)
        self.assertEqual(self.path.read_bytes(), b"image")

    def test_failed_write_leaves_no_partial_file(self):
        self.answer("data:image/png;base64,eA==")
        real_open = open

        def failing_open(path, mode):
            stream = real_open(path, mode)
            stream.write = MagicMock(side_effect=OSError("disk full"))
            return stream

        with patch("builtins.open", failing_open), self.assertRaisesRegex(ServiceError, "disk full"):
            captcha.save_captcha_image(self.device, 3, self.path)
        self.assertFalse(self.path.exists())

    def test_hyphen_answer_after_separator(self):
        args = arguments.parse_args(["captcha", "solve", "3", "--", "-abc"])
        self.assertEqual(args.values, [3, "-abc"])

    def test_solve_and_skip_report_refusal(self):
        self.answer(False)
        for call in (lambda: captcha.solve_captcha(self.device, 3, "x"),
                     lambda: captcha.skip_captcha(self.device, 3)):
            with self.assertRaises(ServiceError):
                call()

    def test_argument_shapes(self):
        self.assertEqual(arguments.parse_args(["captcha"]).action, "list")
        self.assertEqual(arguments.parse_args(["captcha", "solve", "3", "ab cd"]).values, [3, "ab cd"])
        for argv in (["captcha", "skip"], ["captcha", "save", "3"], ["captcha", "skip", "x"],
                     ["captcha", "skip", "3", "--json"]):
            with self.subTest(argv=argv), patch("sys.stderr", new_callable=io.StringIO), \
                    self.assertRaises(SystemExit):
                arguments.parse_args(argv)

    def test_list_as_json(self):
        self.answer([{"id": 3, "hoster": "example.com"}])
        output = io.StringIO()
        with redirect_stdout(output):
            cli.cmd_captcha(self.device, arguments.parse_args(["captcha", "--json"]))
        self.assertEqual(json.loads(output.getvalue())[0]["id"], 3)


if __name__ == "__main__":
    unittest.main()
