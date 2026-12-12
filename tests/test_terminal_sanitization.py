import contextlib
import io
import unittest

from rich.console import Console

from jdsh import cli, rendering, tui, utils


class TerminalSanitizationTests(unittest.TestCase):
    def test_sanitize_terminal_text_strips_ansi_osc_csi_and_controls(self):
        payload = (
            "\x1b]52;c;ZGF0YQ==\x07"
            "\x1b]8;;https://evil.example\x1b\\click\x1b]8;;\x1b\\"
            "\x1b[31mred\x1b[0m"
            "\x9b2J"
            "\x00\x07\x08\x7f"
        )
        cleaned = utils.sanitize_terminal_text(payload)
        self.assertEqual(cleaned, "clickred")
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x9b", cleaned)
        self.assertNotIn("\x07", cleaned)

    def test_render_status_neutralizes_rich_markup_and_escapes_in_state_and_name(self):
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=120)
        links = [{
            "name": "[link=https://evil.example]click[/link]\x1b]52;c;YWJj\x07",
            "bytesLoaded": 10,
            "bytesTotal": 100,
            "speed": 5,
            "running": True,
            "eta": 10,
            "status": "ok",
            "finished": False,
        }]
        rendering.render_status("[link=https://evil.example]RUNNING[/link]\x1b]0;pwn\x07", links, console=console)
        output = buf.getvalue()
        self.assertNotIn("\x1b]8;", output)
        self.assertNotIn("\x1b]52;", output)
        self.assertNotIn("\x1b]0;", output)
        self.assertIn("[link=https://evil.example]RUNNING[/link]", output)

    def test_render_why_and_list_neutralize_markup_and_escapes(self):
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=160)
        payload = {
            "uuid": 1,
            "name": "\x1b]52;c;YWJj\x07file.zip",
            "controllerState": "[bold red]STOPPED[/bold red]\x1b]0;bad\x07",
            "advancedStatus": {"AvailableStatus": {"id": "ONLINE", "label": "[link=https://evil.example]ok[/link]"}},
            "diagnosis": {
                "state": "WAITING",
                "reason": "[link=https://evil.example]reason[/link]\x1b[31m!",
                "source": "jdownloader",
            },
        }
        rendering.render_why(payload, console=console)
        output = buf.getvalue()
        self.assertNotIn("\x1b]8;", output)
        self.assertNotIn("\x1b]52;", output)
        self.assertNotIn("\x1b]0;", output)

    def test_tui_layout_strips_ansi_and_osc_from_names_status_and_state(self):
        layout = tui.generate_layout(
            "RUNNING\x1b]0;evil\x07",
            [{"uuid": 1, "name": "\x1b]52;c;YWJj\x07movie.mkv", "bytesLoaded": 1, "bytesTotal": 2, "speed": 1, "eta": 1}],
            [{"uuid": 2, "name": "archive\x1b[31m.zip", "status": "\x1b]8;;https://evil.example\x07wait", "bytesTotal": 10}],
            width=120,
            height=24,
        )
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=120, height=24)
        console.print(layout)
        output = buf.getvalue()
        self.assertNotIn("\x1b]52;", output)
        self.assertNotIn("\x1b]8;", output)
        self.assertNotIn("\x1b]0;", output)

    def test_cli_execute_sanitizes_stderr_error_messages(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                cli._execute(lambda: (_ for _ in ()).throw(RuntimeError("boom \x1b]52;c;YWJj\x07\x1b[31mred")))
        self.assertEqual(stderr.getvalue(), "Error: boom red\n")


if __name__ == "__main__":
    unittest.main()
