import contextlib
import io
import unittest

from rich.console import Console

from jdsh import cli, rendering, tui, utils


class TerminalSanitizationTests(unittest.TestCase):
    def test_sanitize_terminal_text_strips_ansi_osc_csi_c1_bidi_and_normalizes_whitespace(self):
        payload = (
            "\x1b]52;c;ZGF0YQ==\x07"
            "\x1b]0;title\x9cpreserved"
            "\x9d0;c1osc\x9c"
            "\x1b]8;;https://evil.example\x1b\\click\x1b]8;;\x1b\\"
            "\x1b[31mred\x1b[0m"
            "\x9b2J"
            "\u202egpj.exe"
            "\x00\x07\x08\x7f"
        )
        cleaned = utils.sanitize_terminal_text(payload)
        self.assertEqual(cleaned, "preservedclickredgpj.exe")
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x9b", cleaned)
        self.assertNotIn("\x9c", cleaned)
        self.assertNotIn("\u202e", cleaned)

        self.assertEqual(utils.sanitize_terminal_text("a\tb\r\nc", keep_newlines=True), "a b\nc")
        self.assertEqual(utils.sanitize_terminal_text("a\tb\r\nc", keep_newlines=False), "a b c")

    def test_render_status_neutralizes_rich_markup_and_escapes_in_state_and_name(self):
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=200)
        links = [{
            "name": "[link=https://x]ok[/link]\x1b]52;c;YWJj\x07\nline2",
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
        self.assertIn("[link=https://x]ok[/link] line2", output)

    def test_render_why_and_list_neutralize_markup_and_escapes(self):
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=200)
        payload = {
            "uuid": 1,
            "name": "\x1b]52;c;YWJj\x07file\u202egpj.exe",
            "controllerState": "[bold red]STOPPED[/bold red]\x1b]0;bad\x07",
            "advancedStatus": {"AvailableStatus": {"id": "ONLINE", "label": "[link=https://evil.example]ok[/link]"}},
            "diagnosis": {
                "state": "WAITING",
                "reason": "[link=https://evil.example]reason[/link]\x1b[31m!",
                "source": "jdownloader",
            },
        }
        rendering.render_why(payload, console=console)
        why_out = buf.getvalue()
        self.assertNotIn("\x1b]8;", why_out)
        self.assertNotIn("\x1b]52;", why_out)
        self.assertNotIn("\x1b]0;", why_out)
        self.assertNotIn("\x1b[31m", why_out)
        self.assertNotIn("\u202e", why_out)
        self.assertIn("[bold red]STOPPED[/bold red]", why_out)

        list_buf = io.StringIO()
        list_console = Console(file=list_buf, force_terminal=True, color_system="standard", width=200)
        links = [{
            "uuid": 1,
            "name": "[link=https://evil.example]item[/link]\x1b[31m",
            "host": "host\x1b]0;t\x07.example",
            "status": "\x1b]52;c;YWJj\x07wait",
            "bytesLoaded": 0,
            "bytesTotal": 100,
            "running": False,
            "enabled": True,
            "finished": False,
        }]
        rendering.render_list(links, detail=False, console=list_console)
        rendering.render_list(links, detail=True, console=list_console)
        list_out = list_buf.getvalue()
        self.assertNotIn("\x1b]8;", list_out)
        self.assertNotIn("\x1b]52;", list_out)
        self.assertNotIn("\x1b]0;", list_out)
        self.assertNotIn("\x1b[31m", list_out)
        self.assertIn("[link=https://evil.example]item[/link]", list_out)

    def test_render_show_check_packages_grabber_and_message_sanitize(self):
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=True, color_system="standard", width=200)
        rendering.render_show(
            {
                "link": {"uuid": 1, "name": "a\x1b]0;t\x07", "url": "https://example.com/\x1b[31m"},
                "package": {"uuid": 2, "name": "pkg\x1b]52;c;YWJj\x07"},
                "downloadUrls": {"CONTENT": {"https://example.com/\x1b[31m": [1]}},
                "diagnosis": {"state": "WAITING", "reason": "r\x1b[31m", "source": "jdownloader"},
            },
            1,
            console=console,
        )
        rendering.render_check(
            {"uuid": 1, "name": "a\x1b[31m", "availableStatus": {"id": "ONLINE", "label": "[link=https://evil.example]x[/link]"}},
            console=console,
        )
        rendering.render_packages(
            [{"uuid": 2, "name": "pkg\x1b[31m", "matchedCount": 1, "linkCount": 1, "bytesLoaded": 0, "bytesTotal": 10, "states": {"WAITING": 1}, "hosts": ["h\x1b[31m"]}],
            console=console,
        )
        rendering.render_grabber(
            [{"uuid": 3, "packageUUID": 4, "enabled": True, "availability": "ONLINE", "host": "h\x1b[31m", "name": "g\x1b]0;x\x07"}],
            detail=True,
            console=console,
        )
        rendering.render_message("msg\x1b]52;c;YWJj\x07\x1b[31m", console=console)
        output = buf.getvalue()
        self.assertNotIn("\x1b]8;", output)
        self.assertNotIn("\x1b]52;", output)
        self.assertNotIn("\x1b]0;", output)
        self.assertNotIn("\x1b[31m", output)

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
        self.assertNotIn("\x1b[31m", output)

    def test_cli_execute_sanitizes_stderr_error_messages(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                cli._execute(lambda: (_ for _ in ()).throw(RuntimeError("boom \x1b]52;c;YWJj\x07\x1b[31mred\nforged")))
        self.assertEqual(stderr.getvalue(), "Error: boom red forged\n")


if __name__ == "__main__":
    unittest.main()
