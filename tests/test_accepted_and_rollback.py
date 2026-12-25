"""Refused requests and failed rollbacks must be reported, not swallowed."""

import unittest
from unittest.mock import MagicMock

from jdsh import move_completed, services, tui_actions
from jdsh.client import JDClient
from jdsh.errors import ServiceError


class RefusedRequestTests(unittest.TestCase):
    def test_controller_and_cleanup_refusals_raise(self):
        cases = (
            ("start", services.start_downloads, "downloadcontroller.start_downloads"),
            ("stop", services.stop_downloads, "downloadcontroller.stop_downloads"),
            ("clear", services.clear_finished_downloads, "downloads.cleanup"),
        )
        for name, operation, method in cases:
            with self.subTest(name=name):
                device = MagicMock()
                group, attr = method.split(".")
                getattr(getattr(device, group), attr).return_value = False
                with self.assertRaisesRegex(ServiceError, f"did not accept the {name} request"):
                    operation(device)

    def test_void_response_is_accepted(self):
        device = MagicMock()
        device.downloads.cleanup.return_value = None
        device.action.return_value = None
        services.clear_finished_downloads(device)
        services.request_online_check(device, [1])

    def test_refused_check_fails_single_all_and_tui(self):
        device = MagicMock()
        device.action.return_value = False
        device.downloads.query_links.return_value = [{"uuid": 1}]
        with self.assertRaisesRegex(services.CheckError, "did not accept the check request"):
            services.check_download(device, 1)
        with self.assertRaisesRegex(services.CheckError, "did not accept the check request"):
            services.check_all_downloads(device)
        with self.assertRaisesRegex(ServiceError, "did not accept the check request"):
            tui_actions.execute_link_action(device, "check", 1)

    def test_refused_toggle_raises(self):
        client = JDClient(api=MagicMock())
        client.device = MagicMock()
        client.device.downloadcontroller.stop_downloads.return_value = False
        client.device.downloadcontroller.start_downloads.return_value = False
        for state, action in (("RUNNING", "stop"), ("STOPPED_STATE", "start")):
            with self.subTest(action=action), \
                    self.assertRaisesRegex(ServiceError, f"did not accept the {action} request"):
                client.toggle_state(state)


class RollbackTests(unittest.TestCase):
    UPDATES = [
        ({"interfaceName": "i", "key": key}, "old", "new", key)
        for key in ("first", "second", "third")
    ]

    def test_unrestored_settings_are_named(self):
        device = MagicMock()
        # writes: first, second, third(refused); rollback: second(refused), first
        device.action.side_effect = [True, True, False, False, True]
        with self.assertRaises(ServiceError) as caught:
            move_completed._apply_config_updates(device, self.UPDATES)
        message = str(caught.exception)
        self.assertIn("update for third", message)
        self.assertIn("may still have their new values: second.", message)

    def test_successful_rollback_keeps_the_original_error(self):
        device = MagicMock()
        device.action.side_effect = [True, False, True]
        with self.assertRaisesRegex(ServiceError, "update for second$"):
            move_completed._apply_config_updates(device, self.UPDATES)

    def test_write_with_no_answer_is_restored_too(self):
        device = MagicMock()
        device.action.side_effect = [True, ConnectionError("lost"), True, True]
        with self.assertRaisesRegex(ConnectionError, "lost"):
            move_completed._apply_config_updates(device, self.UPDATES)
        self.assertEqual(
            [(call.args[1][2], call.args[1][3]) for call in device.action.call_args_list],
            [("first", "new"), ("second", "new"), ("second", "old"), ("first", "old")])

    def test_unanswered_write_that_cannot_be_restored_is_named(self):
        device = MagicMock()
        device.action.side_effect = [ConnectionError("lost"), ConnectionError("still lost")]
        with self.assertRaisesRegex(ServiceError, "may still have their new values: first[.]"):
            move_completed._apply_config_updates(device, self.UPDATES)


if __name__ == "__main__":
    unittest.main()
