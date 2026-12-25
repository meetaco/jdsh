import io
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import cli, services
from jdsh.client import JDClient
from jdsh.errors import ServiceError
from jdsh.tui_runtime import DashboardController, Snapshot
from jdsh.url_validation import validate_submission_url


class PausedControllerTests(unittest.TestCase):
    def test_start_unpauses_a_paused_controller(self):
        for state in ("PAUSE", "PAUSED"):
            with self.subTest(state=state):
                device = MagicMock()
                device.downloadcontroller.get_current_state.return_value = state
                services.start_downloads(device)
                device.downloadcontroller.pause_downloads.assert_called_once_with(False)
                device.downloadcontroller.start_downloads.assert_not_called()

    def test_start_starts_a_stopped_controller(self):
        device = MagicMock()
        device.downloadcontroller.get_current_state.return_value = "STOPPED_STATE"
        services.start_downloads(device)
        device.downloadcontroller.start_downloads.assert_called_once_with()
        device.downloadcontroller.pause_downloads.assert_not_called()

    def test_tui_toggle_unpauses_and_says_so(self):
        client = JDClient(api=MagicMock())
        client.device = MagicMock()
        controller = DashboardController(client, lambda: 0.0)
        controller.snapshot = Snapshot("PAUSE", [], [])
        self.assertEqual(controller.toggle_feedback, "RESUMING...")
        controller.toggle()
        client.device.downloadcontroller.pause_downloads.assert_called_once_with(False)
        client.device.downloadcontroller.start_downloads.assert_not_called()

    def test_refused_unpause_is_reported(self):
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
                    "https://user:s3cret@example.com\uff03@other/?token=abc123"):
            with self.subTest(url=url):
                with self.assertRaises(ServiceError) as caught:
                    validate_submission_url(url)
                self.assertNotIn("s3cret", str(caught.exception))
                self.assertNotIn("abc123", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
