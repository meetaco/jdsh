import io
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from rich.console import Console

from jdsh import cli, services
from jdsh.client import JDClient
from jdsh.errors import ServiceError
from jdsh.tui_runtime import DashboardController, Snapshot
from jdsh.url_validation import validate_submission_url


class PausedControllerTests(unittest.TestCase):
    ORDER = [call.pause_downloads(False), call.start_downloads()]

    def test_start_unpauses_then_starts_without_querying_state(self):
        device = MagicMock()
        services.start_downloads(device)
        self.assertEqual(device.downloadcontroller.mock_calls, self.ORDER)

    def test_refused_unpause_stops_before_start(self):
        device = MagicMock()
        device.downloadcontroller.pause_downloads.return_value = False
        with self.assertRaisesRegex(ServiceError, "unpause"):
            services.start_downloads(device)
        device.downloadcontroller.start_downloads.assert_not_called()

    def test_tui_toggle_unpauses_and_says_so(self):
        client = JDClient(api=MagicMock())
        client.device = MagicMock()
        controller = DashboardController(client, lambda: 0.0)
        controller.snapshot = Snapshot("PAUSE", [], [])
        self.assertEqual(controller.toggle_feedback, "RESUMING...")
        controller.toggle()
        self.assertEqual(client.device.downloadcontroller.mock_calls, self.ORDER)

    def test_refused_tui_unpause_is_reported(self):
        client = JDClient(api=MagicMock())
        client.device = MagicMock()
        client.device.downloadcontroller.pause_downloads.return_value = False
        with self.assertRaisesRegex(ServiceError, "unpause"):
            client.toggle_state("PAUSE")


class RedactedEchoTests(unittest.TestCase):
    URL = "https://user:s3cret@example.com/f.zip?token=abc123"

    def assert_redacted(self, text):
        self.assertIn("example.com", text)
        self.assertNotIn("s3cret", text)
        self.assertNotIn("abc123", text)

    def test_add_clipboard_echo_is_redacted_but_submission_is_not(self):
        args = SimpleNamespace(file=None, clipboard=True, urls=[])
        output = io.StringIO()
        with patch.object(cli.url_inputs, "collect_links", return_value=[self.URL]), \
                patch.object(cli.services, "add_to_grabber", return_value=None) as add:
            cli.cmd_add(None, args, console=Console(file=output, width=200))
        add.assert_called_once_with(None, [self.URL])
        self.assert_redacted(output.getvalue())

    def test_validation_errors_are_redacted(self):
        for url in (self.URL + ",x", self.URL + "\x01",
                    "ftp://user:s3cret@example.com/?token=abc123",
                    "https://user:s3cret@example.com\uff03@other/?token=abc123",
                    "https://user:s3cret@[bad/?token=abc123"):
            with self.subTest(url=url):
                with self.assertRaises(ServiceError) as caught:
                    validate_submission_url(url)
                self.assertNotIn("s3cret", str(caught.exception))
                self.assertNotIn("abc123", str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)
                self.assertIsNone(caught.exception.__context__)


if __name__ == "__main__":
    unittest.main()
