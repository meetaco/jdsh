import subprocess
import unittest
from unittest.mock import patch

from jdsh import clipboard
from jdsh.clipboard import extract_links_from_html, links_from_clipboard_data


class ExtractLinksFromHtmlTests(unittest.TestCase):
    def test_extracts_href_instead_of_display_text(self):
        html = '<a href="https://example.com/target">https://display.invalid/</a>'
        self.assertEqual(extract_links_from_html(html), ["https://example.com/target"])

    def test_extracts_multiple_links(self):
        html = (
            '<p><a href="https://example.com/one">one</a></p>'
            '<a href="https://example.com/two?x=1&amp;y=2">two</a>'
        )
        self.assertEqual(
            extract_links_from_html(html),
            ["https://example.com/one", "https://example.com/two?x=1&y=2"],
        )

    def test_deduplicates_links_while_preserving_order(self):
        html = (
            '<a href="https://example.com/one">first</a>'
            '<a href="https://example.com/two">second</a>'
            '<a href="https://example.com/one">duplicate</a>'
        )
        self.assertEqual(
            extract_links_from_html(html),
            ["https://example.com/one", "https://example.com/two"],
        )


class ClipboardFallbackTests(unittest.TestCase):
    def test_prefers_html_links_over_plain_text(self):
        html = '<a href="https://example.com/from-html">label</a>'
        plain_text = "https://example.com/from-text"
        self.assertEqual(
            links_from_clipboard_data(html, plain_text),
            ["https://example.com/from-html"],
        )

    def test_falls_back_to_plain_text_when_html_has_no_links(self):
        html = "<p>https://display-only.invalid/</p>"
        plain_text = "https://example.com/one\nhttps://example.com/two https://example.com/one"
        self.assertEqual(
            links_from_clipboard_data(html, plain_text),
            ["https://example.com/one", "https://example.com/two"],
        )

    def test_falls_back_when_html_is_whitespace_only(self):
        self.assertEqual(
            links_from_clipboard_data(" \n ", "https://example.com/plain"),
            ["https://example.com/plain"],
        )


class PasteboardReadTests(unittest.TestCase):
    @patch("jdsh.clipboard._resolve_system_binary", return_value="/usr/bin/osascript")
    @patch("jdsh.clipboard.subprocess.run")
    def test_read_pasteboard_type_invokes_osascript(self, mock_run, mock_resolve):
        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='<a href="https://example.com">x</a>', stderr=""
        )

        result = clipboard._read_pasteboard_type("public.html")

        self.assertIn("https://example.com", result)
        mock_resolve.assert_called_once_with("/usr/bin/osascript")
        command = mock_run.call_args.args[0]
        self.assertEqual(command[:3], ["/usr/bin/osascript", "-l", "JavaScript"])
        self.assertIn("public.html", command[-1])
        self.assertEqual(mock_run.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(
            mock_run.call_args.kwargs["timeout"], clipboard._COMMAND_TIMEOUT_SECONDS
        )

    @patch("jdsh.clipboard._resolve_system_binary", return_value="/usr/bin/osascript")
    @patch("jdsh.clipboard.subprocess.run")
    def test_read_pasteboard_type_reports_osascript_error(self, mock_run, _mock_resolve):
        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="pasteboard denied\n"
        )

        with self.assertRaisesRegex(clipboard.ClipboardError, "pasteboard denied"):
            clipboard._read_pasteboard_type("public.html")

    @patch("jdsh.clipboard._resolve_system_binary", return_value="/usr/bin/osascript")
    @patch("jdsh.clipboard.subprocess.run")
    def test_read_pasteboard_type_reports_timeout(self, mock_run, _mock_resolve):
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd=["/usr/bin/osascript"], timeout=clipboard._COMMAND_TIMEOUT_SECONDS
        )

        with self.assertRaisesRegex(clipboard.ClipboardError, "osascript timed out"):
            clipboard._read_pasteboard_type("public.html")

    def test_resolve_system_binary_checks_regular_executable_file(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            exec_file = os.path.join(tmpdir, "tool")
            with open(exec_file, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(exec_file, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
            self.assertEqual(clipboard._resolve_system_binary(exec_file), exec_file)

            non_exec = os.path.join(tmpdir, "not_exec")
            with open(non_exec, "w", encoding="utf-8") as fh:
                fh.write("data\n")
            os.chmod(non_exec, stat.S_IRUSR | stat.S_IWUSR)
            self.assertIsNone(clipboard._resolve_system_binary(non_exec))
            self.assertIsNone(clipboard._resolve_system_binary(tmpdir))
            self.assertIsNone(clipboard._resolve_system_binary(os.path.join(tmpdir, "missing")))

    def test_path_hijack_binaries_are_ignored_for_osascript_and_pbpaste(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            for name in ("osascript", "pbpaste"):
                fake = os.path.join(tmpdir, name)
                with open(fake, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\necho PWNED\n")
                os.chmod(fake, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)

            with patch.dict(os.environ, {"PATH": tmpdir}), \
                 patch.object(clipboard, "_OSASCRIPT_PATH", os.path.join(tmpdir, "missing-osascript")), \
                 patch.object(clipboard, "_PBPASTE_PATH", os.path.join(tmpdir, "missing-pbpaste")), \
                 patch("jdsh.clipboard.subprocess.run") as mock_run:
                with self.assertRaisesRegex(clipboard.ClipboardError, "was not found"):
                    clipboard._read_pasteboard_type("public.html")
                with self.assertRaisesRegex(clipboard.ClipboardError, "was not found"):
                    clipboard._read_plain_text()
                mock_run.assert_not_called()

    def test_read_plain_text_falls_back_to_fixed_pbpaste_path(self):
        with patch.object(clipboard, "_read_pasteboard_type", return_value=""), \
             patch("jdsh.clipboard._resolve_system_binary", return_value="/usr/bin/pbpaste") as mock_resolve, \
             patch("jdsh.clipboard.subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://example.com/plain", stderr=""
            )
            result = clipboard._read_plain_text()
        self.assertEqual(result, "https://example.com/plain")
        mock_resolve.assert_called_once_with("/usr/bin/pbpaste")
        self.assertEqual(mock_run.call_args.args[0], ["/usr/bin/pbpaste"])


class ReadClipboardLinksTests(unittest.TestCase):
    @patch("jdsh.clipboard.sys.platform", "linux")
    def test_non_darwin_raises_clear_error(self):
        with self.assertRaisesRegex(
            clipboard.ClipboardError, "--clipboard is only supported on macOS"
        ):
            clipboard.read_clipboard_links()

    @patch("jdsh.clipboard.sys.platform", "darwin")
    @patch("jdsh.clipboard._read_plain_text")
    @patch(
        "jdsh.clipboard._read_pasteboard_type",
        return_value='<a href="https://example.com/html">label</a>',
    )
    def test_read_prefers_html_without_reading_plain_text(self, mock_html, mock_plain):
        self.assertEqual(clipboard.read_clipboard_links(), ["https://example.com/html"])
        mock_html.assert_called_once_with("public.html")
        mock_plain.assert_not_called()

    @patch("jdsh.clipboard.sys.platform", "darwin")
    @patch(
        "jdsh.clipboard._read_plain_text",
        return_value="https://example.com/one https://example.com/one https://example.com/two",
    )
    @patch("jdsh.clipboard._read_pasteboard_type", return_value="<p>no links</p>")
    def test_read_falls_back_to_plain_text(self, mock_html, mock_plain):
        self.assertEqual(
            clipboard.read_clipboard_links(),
            ["https://example.com/one", "https://example.com/two"],
        )
        mock_html.assert_called_once_with("public.html")
        mock_plain.assert_called_once_with()

    @patch("jdsh.clipboard.sys.platform", "darwin")
    @patch("jdsh.clipboard._read_plain_text")
    @patch(
        "jdsh.clipboard._read_pasteboard_type",
        side_effect=clipboard.ClipboardError("html reader failed"),
    )
    def test_html_reader_failure_is_not_downgraded_to_plain_text(self, _mock_html, mock_plain):
        with self.assertRaisesRegex(clipboard.ClipboardError, "html reader failed"):
            clipboard.read_clipboard_links()
        mock_plain.assert_not_called()


if __name__ == "__main__":
    unittest.main()
