"""check --force feedback, comment redaction and narrow TUI polling."""

import unittest
from io import StringIO
from unittest.mock import MagicMock

from rich.console import Console

from jdsh import client, rendering, services
from jdsh.url_redaction import redact_link_record


def _device(finished=False, running=False, status="TRUE"):
    device = MagicMock()
    link = {"uuid": 1, "name": "a", "finished": finished, "running": running,
            "advancedStatus": {"AvailableStatus": {"id": status}}}
    device.downloads.query_links.return_value = [link]
    return device


def _check(device, force=True):
    ticks = iter(range(100))
    return services.check_download(device, 1, force=force, clock=lambda: next(ticks),
                                   sleep=lambda _: None)


class CheckForceTests(unittest.TestCase):
    def test_reports_why_force_was_not_applied(self):
        for kwargs, reason in (({"finished": True}, "already finished"),
                               ({"running": True}, "already running"),
                               ({"status": "FALSE"}, "not online")):
            with self.subTest(reason=reason):
                device = _device(**kwargs)
                result = _check(device)
                self.assertFalse(result["force"]["requested"])
                self.assertIn(reason, result["force"]["skippedReason"])
                device.downloads.force_download.assert_not_called()

    def test_unknown_state_is_not_reported_as_finished(self):
        result = _check(_device(finished=None))
        self.assertIn("did not report", result["force"]["skippedReason"])

    def test_reports_requested_and_omits_key_without_force(self):
        self.assertEqual(_check(_device())["force"], {"requested": True, "skippedReason": None})
        self.assertNotIn("force", _check(_device(), force=False))

    def test_refused_force_is_not_reported_as_requested(self):
        device = _device()
        device.downloads.force_download.return_value = False
        with self.assertRaises(services.CheckActionError) as raised:
            _check(device)
        self.assertFalse(raised.exception.result["force"]["requested"])

    def test_render(self):
        for force, expected in (({"requested": True, "skippedReason": None}, "requested"),
                                ({"requested": False, "skippedReason": "x"}, "not applied: x"),
                                ({"requested": False, "skippedReason": None}, "failed")):
            stream = StringIO()
            rendering.render_check({"uuid": 1, "force": force},
                                   console=Console(file=stream, width=100))
            self.assertIn(expected, stream.getvalue())


class CommentRedactionTests(unittest.TestCase):
    def test_link_and_package_comments(self):
        comment = "see http://user:secret@host/a?token=abc and more"
        record = {"comment": comment, "name": "n"}
        redacted = redact_link_record(record)["comment"]
        self.assertNotIn("secret", redacted)
        self.assertNotIn("abc", redacted)
        self.assertTrue(redacted.endswith(" and more"))
        self.assertEqual(record["comment"], comment)

        device = MagicMock()
        device.downloads.query_links.return_value = [{"uuid": 1, "packageUUID": 2}]
        device.downloads.query_packages.return_value = [{"uuid": 2, "comment": comment}]
        device.action.return_value = []
        self.assertNotIn("secret", services.show_download(device, 1)["package"]["comment"])


class QuotedCredentialTests(unittest.TestCase):
    def test_apostrophes_do_not_end_the_url(self):
        redacted = redact_link_record(
            {"comment": "'http://u:pa'ss@h/x?token=ab'cd', done."})["comment"]
        for secret in ("pa'ss", "ss@", "ab'", "cd'"):
            self.assertNotIn(secret, redacted)
        self.assertTrue(redacted.startswith("'http://"))
        self.assertTrue(redacted.endswith("', done."))


class NarrowPollingTests(unittest.TestCase):
    def setUp(self):
        self.links = [{"uuid": 0, "enabled": True, "finished": False}] + [
            {"uuid": i, "finished": True} for i in range(1, client.LARGE_FINISHED_COUNT + 2)
        ]
        self.counter = 7
        self.queries = []
        self.jd = client.JDClient(api=MagicMock())
        self.jd.device = MagicMock()
        self.jd.device.action.side_effect = (
            lambda path, params: -1 if params[0] == self.counter else self.counter)
        self.jd.device.downloads.query_links.side_effect = self.query
        self.now = 0.0
        self.jd.clock = lambda: self.now

    def query(self, params):
        self.queries.append(params[0].get("linkUUIDs"))
        ids = params[0].get("linkUUIDs")
        return [link for link in self.links if ids is None or link["uuid"] in ids]

    def poll(self):
        _, _, unfinished = self.jd.fetch_stats()
        return [link["uuid"] for link in unfinished]

    def test_narrows_then_rereads_on_change_and_expiry(self):
        self.assertEqual([self.poll(), self.poll(), self.poll()], [[0]] * 3)
        self.assertEqual(self.queries, [None, None, [0]])
        self.counter = 8
        self.poll()
        self.poll()
        self.assertEqual(self.queries[3:], [None, [0]])
        self.now += client.FULL_POLL_SECONDS
        self.poll()
        self.assertIsNone(self.queries[-1])

    def test_no_unfinished_links_never_sends_an_empty_filter(self):
        self.links = self.links[1:]
        self.poll()
        self.poll()
        count = len(self.queries)
        self.assertEqual(self.poll(), [])
        self.assertEqual(len(self.queries), count)

    def test_counter_failures_fall_back_to_full_reads(self):
        for failure in (RuntimeError("no such method"), None, True):
            with self.subTest(failure=failure):
                self.setUp()
                self.jd.device.action.side_effect = (
                    failure if isinstance(failure, Exception) else lambda *_: failure)
                self.assertEqual([self.poll() for _ in range(4)], [[0]] * 4)
                self.assertEqual(self.queries, [None] * 4)

    def test_small_lists_are_always_read_whole(self):
        self.links = self.links[:3]
        self.poll()
        self.poll()
        self.assertEqual(self.queries, [None, None])
        self.jd.device.action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
