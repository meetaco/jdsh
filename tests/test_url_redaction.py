import io
import unittest
from unittest.mock import MagicMock, patch

from jdsh import arguments, services, url_inputs, utils


class UrlRedactionTests(unittest.TestCase):
    def test_redact_url_credentials_masks_userinfo_and_sensitive_query_params(self):
        self.assertEqual(
            utils.redact_url_credentials("https://alice:s3cr3t@example.com:8443/path/file.zip?page=1&token=abc123&X-Amz-Signature=deadbeef"),
            "https://***:***@example.com:8443/path/file.zip?page=1&token=%2A%2A%2A&X-Amz-Signature=%2A%2A%2A",
        )
        self.assertEqual(
            utils.redact_url_credentials("https://alice@example.com/file.zip"),
            "https://***@example.com/file.zip",
        )
        self.assertEqual(
            utils.redact_url_credentials("https://example.com/file.zip?page=2&lang=en"),
            "https://example.com/file.zip?page=2&lang=en",
        )

    def test_show_download_redacts_link_url_and_download_urls(self):
        device = MagicMock()
        link = {
            "uuid": 10,
            "name": "secret.zip",
            "url": "https://user:pass@cdn.example.com/file.zip?api_key=mykey&id=5",
            "packageUUID": None,
        }
        device.downloads.query_links.return_value = [link]
        device.action.return_value = {
            "https://user:pass@cdn.example.com/file.zip?token=tok123": [10],
        }
        payload = services.show_download(device, 10)
        self.assertNotIn("pass", payload["link"]["url"])
        self.assertNotIn("mykey", payload["link"]["url"])
        self.assertIn("id=5", payload["link"]["url"])
        # Original dict is not mutated.
        self.assertIn("pass", link["url"])
        for urls in payload["downloadUrls"].values():
            for key in urls:
                self.assertNotIn("pass", key)
                self.assertNotIn("tok123", key)

    def test_list_downloads_and_grabber_detail_redact_urls(self):
        device = MagicMock()
        device.downloads.query_links.return_value = [
            {"uuid": 1, "name": "a.zip", "url": "https://u:p@host.example/a.zip?secret=xyz"},
        ]
        rows = services.list_downloads(device, detail=True)
        self.assertNotIn("u:p", rows[0]["url"])
        self.assertNotIn("xyz", rows[0]["url"])

        device.linkgrabber.query_links.return_value = [
            {"uuid": 2, "packageUUID": 3, "name": "b.zip", "url": "https://host.example/b.zip?auth=tok"},
        ]
        grabber_rows = services.list_grabber_links(device, detail=True)
        self.assertNotIn("tok", grabber_rows[0]["url"])

    def test_add_file_dash_reads_urls_from_stdin(self):
        args = arguments.parse_args(["add", "-f", "-"])
        self.assertEqual(args.file, "-")
        with patch("sys.stdin", io.StringIO("https://example.com/one.zip\n\nhttps://example.com/two.zip\n")):
            links = url_inputs.collect_links(args.urls, file_path=args.file)
        self.assertEqual(links, ["https://example.com/one.zip", "https://example.com/two.zip"])


if __name__ == "__main__":
    unittest.main()
