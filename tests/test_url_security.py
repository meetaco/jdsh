import io
import unittest
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import arguments, cli, clipboard, services
from jdsh.errors import ServiceError


class UrlSecurityTests(unittest.TestCase):
    def test_clipboard_html_filters_non_http_and_hidden_links(self):
        html = (
            '<a href="file:///etc/passwd">local</a>'
            '<a href="javascript:alert(1)">js</a>'
            '<a href="data:text/plain;base64,SGk=">data</a>'
            '<a href="https://evil.example/hidden1" hidden>h1</a>'
            '<a href="https://evil.example/hidden2" style="display: none">h2</a>'
            '<a href="https://evil.example/hidden3" style="visibility:hidden">h3</a>'
            '<a href="https://evil.example/hidden4" style="opacity: 0">h4</a>'
            '<a href="https://evil.example/hidden5" style="font-size: 0px">h5</a>'
            '<a href="https://evil.example/hidden6" style="opacity: .0 !important">h6</a>'
            '<a href="https://evil.example/hidden7" style="display:/*x*/none">h7</a>'
            '<div style="display:none"><a href="https://evil.example/ancestor">h8</a></div>'
            '<template><a href="https://evil.example/tpl">h9</a></template>'
            '<a href="http://[invalid">broken</a>'
            '<a href="https://example.com/visible.zip">visible</a>'
        )
        self.assertEqual(
            clipboard.extract_links_from_html(html),
            ["https://example.com/visible.zip"],
        )

    def test_validate_submission_url_allows_valid_http_and_https(self):
        for url in (
            "https://example.com/file.zip",
            "http://downloads.example.org:8080/a/b?x=1&y=2#frag",
            "https://192.168.1.50/archive.tar.gz",
        ):
            with self.subTest(url=url):
                self.assertEqual(services.validate_submission_url(url), url)

    def test_validate_submission_url_rejects_disallowed_schemes_and_delimiters(self):
        bad_urls = [
            "",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "ftp://example.com/file.bin",
            "data:text/html,hello",
            "https:///missing-host",
            "http://./",
            "http://.../",
            "https://example.com/a,https://evil.example/b",
            "https://example.com/a https://evil.example/b",
            "https://example.com/a\nhttps://evil.example/b",
            "https://example.com/\x1b[31mred",
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(ServiceError):
                    services.validate_submission_url(url)

    def test_validate_submission_url_blocks_loopback_and_link_local_ssrf(self):
        blocked = [
            "http://127.0.0.1:3128/downloadsV2/queryLinks",
            "http://localhost:3128/",
            "http://sub.localhost/test",
            "http://[::1]:3128/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[fe80::1]/secret",
            "http://0.0.0.0:8000/",
            "http://2130706433:3128/",
            "http://0x7f000001:3128/",
            "http://127.1:3128/",
            "http://0177.0.0.1:3128/",
            "http://0/",
            "http://2852039166/latest/meta-data/",
            "http://[::ffff:127.0.0.1]:3128/",
            "http://[::ffff:169.254.169.254]/latest/meta-data/",
        ]
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(ServiceError):
                    services.validate_submission_url(url)

    def test_add_to_grabber_and_replace_reject_invalid_url_before_api_call(self):
        device = MagicMock()
        with self.assertRaises(ServiceError):
            services.add_to_grabber(device, [])
        device.linkgrabber.add_links.assert_not_called()

        with self.assertRaises(ServiceError):
            services.add_to_grabber(device, ["https://example.com/ok.zip", "file:///etc/passwd"])
        device.linkgrabber.add_links.assert_not_called()

        with self.assertRaises(ServiceError):
            services.replace_download(device, 123, "http://169.254.169.254/latest/meta-data/")
        device.linkgrabber.add_links.assert_not_called()
        device.downloads.remove_links.assert_not_called()

    def test_cmd_add_clipboard_displays_submitted_urls(self):
        device = MagicMock()
        device.linkgrabber.add_links.return_value = {"id": 42}
        buf = io.StringIO()
        console = Console(file=buf, force_terminal=False, width=120)
        args = arguments.parse_args(["add", "--clipboard"])
        with patch.object(
            clipboard,
            "read_clipboard_links",
            return_value=["https://example.com/one.zip", "https://example.com/two.zip"],
        ):
            cli.cmd_add(device, args, console=console)
        output = buf.getvalue()
        self.assertIn("https://example.com/one.zip", output)
        self.assertIn("https://example.com/two.zip", output)

    def test_services_reexports_validate_submission_url(self):
        from jdsh import url_validation

        self.assertIs(services.validate_submission_url, url_validation.validate_submission_url)
        self.assertEqual(
            url_validation.validate_submission_url("https://example.com/file.zip"),
            "https://example.com/file.zip",
        )


if __name__ == "__main__":
    unittest.main()
