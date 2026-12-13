import io
import unittest
from unittest.mock import MagicMock, patch

from jdsh import arguments, services, url_inputs, url_redaction, utils


class UrlRedactionTests(unittest.TestCase):
    def test_redact_url_credentials_masks_userinfo_query_fragment_and_edge_cases(self):
        self.assertEqual(
            utils.redact_url_credentials(
                "https://alice:s3cr3t@example.com:8443/path/file.zip?flag&page=1&token=abc123&X-Amz-Signature=deadbeef"
            ),
            "https://***:***@example.com:8443/path/file.zip?flag&page=1&token=***&X-Amz-Signature=***",
        )
        self.assertEqual(
            utils.redact_url_credentials("https://alice@example.com/file.zip"),
            "https://***@example.com/file.zip",
        )
        self.assertEqual(
            utils.redact_url_credentials("https://example.com/file.zip?page=2&lang=en"),
            "https://example.com/file.zip?page=2&lang=en",
        )
        # Protocol-relative URL
        self.assertEqual(
            utils.redact_url_credentials("//alice:pass@example.com/file.zip?token=t1"),
            "//***:***@example.com/file.zip?token=***",
        )
        # Fragment token (OAuth)
        self.assertEqual(
            utils.redact_url_credentials("https://example.com/cb#access_token=secret&state=ok"),
            "https://example.com/cb#access_token=***&state=ok",
        )
        # GCS & CloudFront signed URLs
        gcs = utils.redact_url_credentials(
            "https://storage.googleapis.com/b/f?X-Goog-Signature=sig1&X-Goog-Credential=cred1&Policy=pol1&Key-Pair-Id=kp1"
        )
        for leaked in ("sig1", "cred1", "pol1", "kp1"):
            self.assertNotIn(leaked, gcs)
        # Password containing '[' that causes urlsplit ValueError
        bracket_pw = utils.redact_url_credentials("https://alice:p[ass@example.com/file.zip?token=tok9")
        self.assertNotIn("p[ass", bracket_pw)
        self.assertNotIn("tok9", bracket_pw)
        # Nested credentialed URL in query parameter
        nested = utils.redact_url_credentials(
            "https://proxy.example.com/go?redirect=https%3A%2F%2Fu%3Apw%40cdn.example.com%2Ff%3Ftoken%3Dt2"
        )
        self.assertNotIn("u:pw", nested)
        self.assertNotIn("t2", nested)

    def test_redact_url_values_merges_colliding_keys(self):
        data = {
            "https://user1:pw1@cdn.example/f": [1],
            "https://user2:pw2@cdn.example/f": [2],
        }
        redacted = utils.redact_url_values(data)
        self.assertEqual(redacted, {"https://***:***@cdn.example/f": [1, 2]})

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

    def test_add_file_dash_reads_urls_from_stdin_with_bom_and_mixed_positionals(self):
        for argv, expected_urls in (
            (["add", "-f", "-"], []),
            (["add", "https://example.com/pos.zip", "-f", "-"], ["https://example.com/pos.zip"]),
            (["add", "https://example.com/pos.zip", "--file", "-"], ["https://example.com/pos.zip"]),
            (["add", "https://example.com/pos.zip", "--file=-"], ["https://example.com/pos.zip"]),
        ):
            with self.subTest(argv=argv):
                args = arguments.parse_args(argv)
                self.assertEqual(args.file, "-")
                self.assertEqual(args.urls, expected_urls)
                with patch("sys.stdin", io.StringIO("\ufeffhttps://example.com/one.zip\n\nhttps://example.com/two.zip\n")):
                    links = url_inputs.collect_links(args.urls, file_path=args.file)
                self.assertEqual(
                    links,
                    expected_urls + ["https://example.com/one.zip", "https://example.com/two.zip"],
                )

    def test_utils_reexports_url_redaction_public_helpers(self):
        self.assertIs(utils.redact_url_credentials, url_redaction.redact_url_credentials)
        self.assertIs(utils.redact_url_values, url_redaction.redact_url_values)
        self.assertIs(utils.redact_link_record, url_redaction.redact_link_record)
        self.assertEqual(
            url_redaction.redact_url_credentials("https://alice:pw@example.com/file.zip"),
            "https://***:***@example.com/file.zip",
        )


if __name__ == "__main__":
    unittest.main()
