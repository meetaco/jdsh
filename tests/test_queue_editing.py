"""move/unskip/stopmark, LinkGrabber editing, extraction, connections and after-extraction."""

import json
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, call

from jdsh import arguments, connection_limits, move_completed, queue_editing, services
from jdsh.errors import ServiceError
from jdsh.move_completed_script import build_event_script, build_extraction_script


def _queue(links=(), packages=()):
    device = MagicMock()

    def action(path, params=()):
        if path.endswith("/queryLinks"):
            return [dict(row) for row in links]
        if path.endswith("/queryPackages"):
            return [dict(row) for row in packages]
        return None

    device.action.side_effect = action
    return device


def _mutations(device):
    return [entry for entry in device.action.call_args_list if "/query" not in entry.args[0]]


class MoveTests(unittest.TestCase):
    def test_links_to_top_or_after(self):
        links = [{"uuid": 1, "packageUUID": 9}, {"uuid": 2, "packageUUID": 9}]
        device = _queue(links, [{"uuid": 9}])
        queue_editing.move_links(device, [1], 9)
        queue_editing.move_links(device, [1], 9, after=2, grabber=True)
        self.assertEqual(_mutations(device), [
            call("/downloadsV2/moveLinks", [[1], -1, 9]),
            call("/linkgrabberv2/moveLinks", [[1], 2, 9]),
        ])

    def test_unknown_or_misplaced_ids_send_nothing(self):
        links = [{"uuid": 1, "packageUUID": 9}, {"uuid": 2, "packageUUID": 8}]
        for args, kwargs in ((([3], 9), {}), (([1], 7), {}), (([1], 9), {"after": 2})):
            with self.subTest(args=args, kwargs=kwargs):
                device = _queue(links, [{"uuid": 9}])
                with self.assertRaises(ServiceError):
                    queue_editing.move_links(device, *args, **kwargs)
                self.assertEqual(_mutations(device), [])

    def test_packages(self):
        device = _queue(packages=[{"uuid": 1}, {"uuid": 2}])
        queue_editing.move_packages(device, [1], after=2)
        self.assertEqual(_mutations(device), [call("/downloadsV2/movePackages", [[1], 2])])
        with self.assertRaises(ServiceError):
            queue_editing.move_packages(_queue(), [1])

    def test_argument_combinations(self):
        for argv in ("move 1", "move --to 2", "move 1 --package 2", "move 1 --to 2 --after 1",
                     "stopmark 1 --clear", "extraction start", "extraction cancel",
                     "extraction list 1", "connections --max 0", "connections --max 21",
                     "connections --json --max 2",
                     "move-completed --incomplete /a --completed /b --include-archives --after-extraction"):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                arguments.parse_args(argv.split())
        self.assertTrue(arguments.parse_args("enable --grabber --package 2".split()).grabber)
        self.assertTrue(arguments.parse_args("disable 1 --grabber".split()).grabber)


class ControlTests(unittest.TestCase):
    def test_unskip_sends_link_ids_first(self):
        device = MagicMock()
        queue_editing.unskip(device, [1], [2])
        device.action.assert_called_once_with("/downloadsV2/unskip", [[1], [2], None])

    def test_stop_mark_states(self):
        for answers, expected in (([-1], "none"), ([0, None], "hidden"), ([5, None], "set"),
                                  ([5, {"uuid": 5, "name": "a"}], "set")):
            device = MagicMock()
            device.action.side_effect = answers
            self.assertEqual(queue_editing.stop_mark(device)["state"], expected)

    def test_stop_mark_changes_and_grabber_package_moves(self):
        device = _queue([{"uuid": 5}], [{"uuid": 1}])
        queue_editing.set_stop_mark(device, 5)
        queue_editing.clear_stop_mark(device)
        queue_editing.move_packages(device, [1], grabber=True)
        self.assertEqual(_mutations(device), [
            call("/downloadsV2/setStopMark", [5, -1]),
            call("/downloadsV2/removeStopMark", []),
            call("/linkgrabberv2/movePackages", [[1], -1]),
        ])
        for argv in ("stopmark 1 --json", "stopmark --clear --json"):
            with self.assertRaises(SystemExit):
                arguments.parse_args(argv.split())
        self.assertEqual(connection_limits.per_host_value(" 2 "), 2)

    def test_grabber_settings_use_the_grabber_namespace(self):
        device = MagicMock()
        services.set_download_priority(device, "low", [1], grabber=True)
        services.rename_download(device, "n", package_ids=[2], grabber=True)
        services.set_download_directory(device, "/d", [2], grabber=True)
        queue_editing.set_grabber_enabled(device, False, [1])
        self.assertEqual([entry.args[0] for entry in device.action.call_args_list], [
            "/linkgrabberv2/setPriority", "/linkgrabberv2/renamePackage",
            "/linkgrabberv2/setDownloadDirectory", "/linkgrabberv2/setEnabled",
        ])

    def test_extraction(self):
        device = MagicMock()
        device.action.return_value = {"11": True}
        self.assertEqual(services.start_extraction(device, [1]), 1)
        device.action.return_value = False
        with self.assertRaises(ServiceError):
            services.cancel_extraction(device, 11)

    def test_connection_limits_write_only_what_was_given(self):
        entries = [{"interfaceName": "g", "key": key, "storage": None, "value": 1}
                   for key in connection_limits.KEYS.values()]
        for kwargs, written in (
            ({"max_downloads": 5}, [("MaxSimultaneDownloads", 5)]),
            ({"per_host": "off"}, [("MaxDownloadsPerHostEnabled", False)]),
            ({"per_host": 2}, [("MaxSimultaneDownloadsPerHost", 2), ("MaxDownloadsPerHostEnabled", True)]),
        ):
            with self.subTest(kwargs=kwargs):
                device = MagicMock()
                device.action.side_effect = lambda path, params: entries if path == "/config/query" else True
                connection_limits.set_connection_limits(device, **kwargs)
                self.assertEqual([(c.args[1][2], c.args[1][3]) for c in device.action.call_args_list
                                  if c.args[0] == "/config/set"], written)


class ExtractionScriptConfigTests(unittest.TestCase):
    def test_status_reports_a_missing_extraction_entry(self):
        finished = {"script": build_event_script("/a", "/b", after_extraction=True), "enabled": True,
                    "eventTrigger": "ON_PACKAGE_FINISHED"}
        device = MagicMock()
        device.action.side_effect = lambda path, params: [
            {"key": "Scripts", "value": [finished]}, {"key": "Enabled", "value": True}]
        status = move_completed.get_move_completed_status(device)
        self.assertFalse(status["configured"])
        self.assertIn("after-extraction", status["inactiveReason"])

    def test_upsert_adds_and_removes_the_second_entry(self):
        finished = {"script": move_completed.build_event_script("/a", "/b")}
        extracted = {"script": build_extraction_script("/a", "/b")}
        user = {"script": "// mine"}
        both = move_completed._upsert_managed_scripts([user, dict(finished, id=1)], [finished, extracted])
        self.assertEqual(both, [user, dict(finished, id=1), extracted])
        self.assertEqual(move_completed._upsert_managed_scripts(both, [finished]), [user, dict(finished, id=1)])


@unittest.skipUnless(shutil.which("node"), "node is required to run the event script")
class ExtractionScriptTests(unittest.TestCase):
    def run_script(self, *, extracted, finished=True, status="SUCCESSFUL", existing=(), fail=(),
                   own_archive="B", initial_comment="", then_package_finishes=False):
        downloads = ["/dl/inc/P/a.rar"]
        harness = f"""
const files = new Set({json.dumps([*downloads, *extracted, *existing])});
const fail = new Set({json.dumps(list(fail))});
const calls = []; let comment = {json.dumps(initial_comment)}; let done = {json.dumps(finished)};
const pkg = {{
  isFinished: () => done, getUUID: () => 7, getDownloadFolder: () => "/dl/inc/P",
  getComment: () => comment, setComment: (value) => {{ comment = value; }},
  getDownloadLinks: () => [{{ isFinished: () => true, getArchive: () => ({{ getArchiveID: () => {json.dumps(own_archive)} }}),
    getExtractionStatus: () => {json.dumps(status)}, getDownloadPath: () => {json.dumps(downloads[0])} }}],
}};
global.archive = {{ getArchiveID: () => "A", getParentArchive: () => null, getDownloadLinks: () => [{{ getPackage: () => pkg }}],
  getExtractedFiles: () => {json.dumps(list(extracted))} }};
global.log = () => {{}};
global.callAPI = (...args) => calls.push(args);
global.getPath = (p) => ({{
  exists: () => files.has(p) || [...files].some((f) => f.startsWith(p + "/")),
  getName: () => p.split("/").pop(), getChildren: () => [...files].filter((f) => f.startsWith(p + "/")),
  delete: () => true,
  moveTo: (dir) => {{ if (fail.has(p)) return false; files.delete(p); files.add(dir + "/" + p.split("/").pop()); return true; }},
}});
{build_extraction_script("/dl/inc", "/dl/done")}
if ({json.dumps(then_package_finishes)}) {{
  done = true; global.package = pkg;
  {build_event_script("/dl/inc", "/dl/done", after_extraction=True)}
}}
console.log(JSON.stringify({{files: [...files].sort(), calls, comment}}));
"""
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_moves_extracted_and_downloaded_files(self):
        out = self.run_script(extracted=["/dl/inc/P/sub/movie.mkv"])
        self.assertEqual(out["files"], ["/dl/done/P/a.rar", "/dl/done/P/sub/movie.mkv"])
        self.assertEqual(out["calls"], [["downloadsV2", "setDownloadDirectory", "/dl/done/P", [7]]])
        self.assertEqual(out["comment"], "")

    def test_downloads_wait_until_every_archive_is_extracted(self):
        for kwargs in ({"finished": False}, {"status": "RUNNING"}):
            with self.subTest(**kwargs):
                out = self.run_script(extracted=["/dl/inc/P/movie.mkv"], **kwargs)
                self.assertEqual(out["files"], ["/dl/done/P/movie.mkv", "/dl/inc/P/a.rar"])
                self.assertEqual(out["calls"], [])

    def test_package_finishing_after_extraction_still_moves_downloads(self):
        out = self.run_script(extracted=["/dl/inc/P/movie.mkv"], finished=False,
                              then_package_finishes=True)
        self.assertEqual(out["files"], ["/dl/done/P/a.rar", "/dl/done/P/movie.mkv"])
        self.assertEqual(len(out["calls"]), 1)

    def test_own_status_need_not_be_stored_yet(self):
        out = self.run_script(extracted=["/dl/inc/P/m"], status="RUNNING", own_archive="A")
        self.assertIn("/dl/done/P/a.rar", out["files"])

    def test_earlier_failure_keeps_its_notice_and_blocks_the_final_move(self):
        notice = "[jdsh] move-completed: earlier"
        out = self.run_script(extracted=["/dl/inc/P/m"], initial_comment=notice,
                              then_package_finishes=True)
        self.assertEqual(out["comment"], notice)
        self.assertEqual(out["files"], ["/dl/done/P/m", "/dl/inc/P/a.rar"])
        self.assertEqual(out["calls"], [])

    def test_outside_nested_conflict_and_failure(self):
        outside = self.run_script(extracted=["/elsewhere/x"])
        self.assertIn("/elsewhere/x", outside["files"])
        nested = self.run_script(extracted=["/dl/inc/P/inner.zip"])
        self.assertIn("another archive", nested["comment"])
        self.assertIn("/dl/inc/P/a.rar", nested["files"])
        conflict = self.run_script(extracted=["/dl/inc/P/x"], existing=["/dl/done/P/x"])
        self.assertIn("already exists", conflict["comment"])
        self.assertIn("/dl/inc/P/x", conflict["files"])
        failed = self.run_script(extracted=["/dl/inc/P/x"], fail=["/dl/inc/P/a.rar"])
        self.assertEqual(failed["files"], ["/dl/inc/P/a.rar", "/dl/inc/P/x"])
        self.assertIn("no files were moved", failed["comment"])


if __name__ == "__main__":
    unittest.main()
