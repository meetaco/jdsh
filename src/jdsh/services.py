"""Download operations shared by CLI and TUI; no terminal output or process exits."""

import logging
import time
from typing import Any, Dict, Iterable, List, Tuple

from .client import (
    CHECK_LINK_STATE_QUERY,
    DOWNLOAD_LINK_STATE_QUERY,
    DOWNLOAD_PACKAGE_STATE_QUERY,
    GRABBER_LINK_STATE_QUERY,
    LIST_LINK_STATE_QUERY,
    STATUS_LINK_STATE_QUERY,
    get_download_urls,
    start_online_status_check,
)
# available_status preserves the former CLI helper: non-dict states return None.
from .diagnostics import available_status, diagnose_link
from .errors import ServiceError, require_accepted
from .download_selection import download_id, select_downloads
from .download_values import priority_value, rename_value, directory_value
from .grabber_view import filter_grabber_links
from .queue_view import filter_links, normalize_search, sort_rows, summarize_packages
from .url_redaction import redact_link_record, redact_url_values
from .url_validation import validate_submission_url as validate_submission_url

CHECK_TIMEOUT_SECONDS = 30.0
CHECK_POLL_INTERVAL_SECONDS = 0.1
CHECK_FAST_COMPLETION_GRACE_SECONDS = 1.0
REPLACE_TIMEOUT_SECONDS = 60.0
REPLACE_POLL_INTERVAL_SECONDS = 0.5
REPLACE_SETTLE_SECONDS = 2.0
REPLACE_QUEUE_TIMEOUT_SECONDS = 10.0


# These thin operations preserve SDK failures for the CLI error boundary. They
# return data only; input collection and success/fallback messages stay in CLI.
def download_status(device) -> Tuple[str, List[Dict[str, Any]]]:
    state = device.downloadcontroller.get_current_state()
    # Query values are immutable scalar flags, so a shallow copy is sufficient.
    links = device.downloads.query_links([STATUS_LINK_STATE_QUERY.copy()])
    return state, links


def list_downloads(device, *, detail: bool = False, search=None, states=(),
                   hosts=(), sort=None, reverse=False) -> List[Dict[str, Any]]:
    search = normalize_search(search)
    query: dict = dict(DOWNLOAD_LINK_STATE_QUERY if detail else LIST_LINK_STATE_QUERY)
    if search is not None or states or hosts or sort is not None:
        query.update(startAt=0, maxResults=-1)
    links = device.downloads.query_links([query])
    result = sort_rows(filter_links(links, search=search, states=states, hosts=hosts),
                       sort=sort, reverse=reverse)
    if detail:
        return [redact_link_record(link) for link in result]
    return result


def list_download_packages(device, *, search=None, states=(), hosts=(),
                           sort=None, reverse=False) -> List[Dict[str, Any]]:
    query = dict(LIST_LINK_STATE_QUERY, startAt=0, maxResults=-1)
    links = device.downloads.query_links([query])
    if not links:
        return []
    # Names and IDs are always returned by queryPackages; request all metadata
    # rows without fetching unrelated optional fields such as comments or paths.
    packages = device.downloads.query_packages([{"startAt": 0, "maxResults": -1}])
    names = {pkg["uuid"]: pkg.get("name") for pkg in packages if pkg.get("uuid") is not None}
    matched = filter_links(links, search=search, states=states, hosts=hosts,
                           package_names=names)
    return sort_rows(summarize_packages(links, matched, names), sort=sort,
                     reverse=reverse, packages=True)


def list_grabber_links(device, *, detail=False, search=None, hosts=(),
                       availability=(), package_ids=(), job_ids=()):
    # Validate scope before querying; job association is supplied by JD, not
    # inferred from names/URLs or before/after snapshots of a shared grabber.
    packages = list(dict.fromkeys(download_id(value) for value in package_ids))
    jobs = list(dict.fromkeys(download_id(value) for value in job_ids))
    query = GRABBER_LINK_STATE_QUERY.copy()
    if detail:
        query.update(url=True, bytesTotal=True, comment=True, priority=True,
                     status=True, variantID=True, variantName=True, variants=True)
    if packages:
        query["packageUUIDs"] = packages
    if jobs:
        query["jobUUIDs"] = jobs
    links = device.linkgrabber.query_links([query])
    result = filter_grabber_links(links, search=search, hosts=hosts,
                                  availability=availability, package_ids=packages)
    if detail:
        return [redact_link_record(link) for link in result]
    return result


def add_to_grabber(device, links: Iterable[str]):
    """Submit once with job association; return a valid server job ID if provided."""
    validated_links = [validate_submission_url(link) for link in links]
    if not validated_links:
        raise ServiceError("No URLs to submit")
    result = device.linkgrabber.add_links([{
        "links": ",".join(validated_links), "autostart": False, "priority": "DEFAULT",
        "assignJobID": True,
    }])
    require_accepted(result, "add")
    if isinstance(result, dict) and "id" in result:
        try:
            return download_id(result["id"])
        except ValueError:
            pass  # Older servers may not provide a usable job ID; never invent one.
    return None


def confirm_grabber_selection(device, link_ids=(), package_ids=()):
    """Move exactly this explicit selection; never expand to all on empty input."""
    selection = select_downloads(link_ids, package_ids)
    result = device.linkgrabber.move_to_downloadlist(list(selection.link_ids), list(selection.package_ids))
    require_accepted(result, "confirm")
    return selection


def confirm_grabber(device) -> int:
    """Legacy all-package operation: snapshot IDs and submit one move request."""
    # uuid/name are set by CrawledPackageAPIStorableV2(pkg) unconditionally;
    # CrawledPackageQuery has no uuid flag. Optional metadata stays unrequested.
    packages = device.linkgrabber.query_packages([{"startAt": 0, "maxResults": -1}])
    if not isinstance(packages, list):
        raise ServiceError("JDownloader returned an invalid LinkGrabber package list")
    if not packages:
        return 0
    if any(not isinstance(package, dict) or "uuid" not in package for package in packages):
        raise ServiceError("JDownloader returned a LinkGrabber package without a uuid")
    # Validate every returned ID before any mutation; do not silently omit a
    # malformed package and claim that all packages were submitted.
    selection = confirm_grabber_selection(device, package_ids=[package["uuid"] for package in packages])
    return len(selection.package_ids)


def apply_download_action(device, action, link_ids=(), package_ids=()):
    """Submit one explicit request; returned selection counts are not effect counts."""
    if action not in ("enable", "disable", "resume", "force", "remove"):
        raise ValueError(f"Unsupported download action: {action}")
    selection = select_downloads(link_ids, package_ids)
    links, packages = list(selection.link_ids), list(selection.package_ids)
    if action in ("enable", "disable"):
        result = device.downloads.set_enabled(action == "enable", links, packages)
    elif action == "resume":
        result = device.action("/downloadsV2/resumeLinks", [links, packages])
    elif action == "force":
        result = device.downloads.force_download(links, packages)
    else:
        result = device.downloads.remove_links(links, packages)
    require_accepted(result, action)
    return selection


def remove_downloads(device, link_ids, package_ids=()):
    return apply_download_action(device, "remove", link_ids, package_ids)


def _namespace(grabber):
    return "linkgrabberv2" if grabber else "downloadsV2"


def _submit_download_setting(device, operation, endpoint, params, selection):
    result = device.action(endpoint, params)
    require_accepted(result, operation)
    return selection


def reset_downloads(device, link_ids=(), package_ids=(), *, confirmed=False):
    selection = select_downloads(link_ids, package_ids)
    if confirmed is not True:
        raise ValueError("reset can delete existing files and discard progress; explicit confirmation is required")
    return _submit_download_setting(device, "reset", "/downloadsV2/resetLinks",
                                    [list(selection.link_ids), list(selection.package_ids)], selection)


def set_download_priority(device, level, link_ids=(), package_ids=(), *, grabber=False):
    selection = select_downloads(link_ids, package_ids)
    level = priority_value(level)
    return _submit_download_setting(device, "priority", f"/{_namespace(grabber)}/setPriority",
                                    [level, list(selection.link_ids), list(selection.package_ids)], selection)


def rename_download(device, name, link_ids=(), package_ids=(), *, grabber=False):
    selection = select_downloads(link_ids, package_ids)
    if len(selection.link_ids) + len(selection.package_ids) != 1:
        raise ValueError("rename requires exactly one link ID or one package ID")
    package = bool(selection.package_ids)
    name = rename_value(name, package=package)
    endpoint = f"/{_namespace(grabber)}/{'renamePackage' if package else 'renameLink'}"
    target = selection.package_ids[0] if package else selection.link_ids[0]
    return _submit_download_setting(device, "rename", endpoint, [target, name], selection)


def set_download_directory(device, path, package_ids, *, grabber=False):
    selection = select_downloads((), package_ids)
    path = directory_value(path)
    return _submit_download_setting(device, "directory", f"/{_namespace(grabber)}/setDownloadDirectory",
                                    [path, list(selection.package_ids)], selection)


def start_downloads(device) -> None:
    """Start or resume. JD ignores a start while paused, so unpause first.

    Each request is a no-op in the states the other one handles, so no state
    query is needed (and none can go stale).
    """
    pause_downloads(device, paused=False)
    require_accepted(device.downloadcontroller.start_downloads(), "start")


def stop_downloads(device) -> None:
    require_accepted(device.downloadcontroller.stop_downloads(), "stop")


def pause_downloads(device, paused: bool = True) -> None:
    result = device.downloadcontroller.pause_downloads(bool(paused))
    require_accepted(result, "pause" if paused else "unpause")


def clear_finished_downloads(device) -> None:
    result = device.downloads.cleanup("DELETE_FINISHED", "REMOVE_LINKS_ONLY", "ALL", [], [])
    require_accepted(result, "clear")


def request_online_check(device, link_ids, package_ids=()) -> None:
    """Ask JDownloader to re-check availability; the check itself runs later."""
    require_accepted(start_online_status_check(device, link_ids, package_ids), "check")


def extraction_queue(device) -> List[Dict[str, Any]]:
    """Archives being extracted or waiting to be."""
    jobs = device.action("/extraction/getQueue", [])
    if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
        raise ServiceError("JDownloader returned an invalid extraction queue")
    return jobs


def start_extraction(device, link_ids=(), package_ids=()) -> int:
    """Return how many extraction jobs JDownloader queued."""
    selection = select_downloads(link_ids, package_ids)
    result = device.action("/extraction/startExtractionNow",
                           [list(selection.link_ids), list(selection.package_ids)])
    if not isinstance(result, dict):
        raise ServiceError("JDownloader returned an invalid extraction result")
    return sum(1 for queued in result.values() if queued)


def cancel_extraction(device, controller_id) -> None:
    result = device.action("/extraction/cancelExtraction", [download_id(controller_id)])
    require_accepted(result, "cancel extraction")


def core_revision(device) -> Any:
    return device.action("/jd/getCoreRevision", [])


class ShowError(ServiceError):
    pass


class CheckError(ServiceError):
    pass


class CheckActionError(CheckError):
    """A forced action failed after availability was refreshed successfully."""

    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


class WhyError(ServiceError):
    pass


def _query_download_link(device, link_id, fields, error_type):
    query = fields.copy()
    query["linkUUIDs"] = [link_id]
    try:
        links = device.downloads.query_links([query])
        return next((link for link in links if link.get("uuid") == link_id), None)
    except Exception as e:
        raise error_type(f"Failed to query download link: {e}") from e


def show_download(device, link_id):
    link = _query_download_link(device, link_id, DOWNLOAD_LINK_STATE_QUERY, ShowError)

    if link is None:
        raise ShowError(f"Download link ID not found: {link_id}")

    package = None
    package_uuid = link.get("packageUUID")
    if package_uuid is not None:
        package_query = DOWNLOAD_PACKAGE_STATE_QUERY.copy()
        package_query["packageUUIDs"] = [package_uuid]
        try:
            packages = device.downloads.query_packages([package_query])
            package = next((pkg for pkg in packages if pkg.get("uuid") == package_uuid), None)
        except Exception as e:
            raise ShowError(f"Failed to query parent package: {e}") from e

    try:
        download_urls = get_download_urls(device, [link_id])
    except Exception as e:
        raise ShowError(f"Failed to query download URLs: {e}") from e

    redacted_link = redact_link_record(link)
    return {
        "link": redacted_link,
        "package": redact_link_record(package),
        "downloadUrls": redact_url_values(download_urls),
        "diagnosis": diagnose_link(redacted_link),
    }


def _query_check_link(device, link_id):
    return _query_download_link(device, link_id, CHECK_LINK_STATE_QUERY, CheckError)


def _wait_for_online_check(device, link_id, initial_status, *, clock=None, sleep=None):
    clock = time.monotonic if clock is None else clock
    sleep = time.sleep if sleep is None else sleep
    initial_id = (initial_status or {}).get("id")
    started_at = clock()
    deadline = started_at + CHECK_TIMEOUT_SECONDS
    saw_unchecked = initial_id == "UNCHECKED"

    while True:
        link = _query_check_link(device, link_id)
        if link is None:
            raise CheckError(f"Download link ID disappeared during check: {link_id}")

        status = available_status(link)
        status_id = (status or {}).get("id")
        now = clock()

        if status_id == "UNCHECKED":
            saw_unchecked = True
        elif status_id is not None:
            if saw_unchecked or status_id != initial_id:
                return link
            # The force re-check can complete before polling observes UNCHECKED.
            # Once the worker has had a short grace period, the latest final
            # status is the best completion signal the API exposes.
            if now - started_at >= CHECK_FAST_COMPLETION_GRACE_SECONDS:
                return link

        if now >= deadline:
            raise CheckError(f"Online status check timed out after {CHECK_TIMEOUT_SECONDS:g}s")
        sleep(CHECK_POLL_INTERVAL_SECONDS)


def _force_skip_reason(link, status_id):
    """Why ``check --force`` leaves a link alone, or None if it may be forced."""
    if link.get("finished") is None or link.get("running") is None:
        return "JDownloader did not report whether the link is idle"
    if link.get("finished") is not False:
        return "the link is already finished"
    if link.get("running") is not False:
        return "the link is already running"
    if status_id not in ("TRUE", "TRUETEMP"):
        return "the link is not online"
    return None


def check_download(device, link_id, *, force=False, clock=None, sleep=None):
    """Refresh availability and optionally force an unfinished online link."""
    initial_link = _query_check_link(device, link_id)
    if initial_link is None:
        raise CheckError(f"Download link ID not found: {link_id}")

    initial_status = available_status(initial_link)
    try:
        request_online_check(device, [link_id])
    except Exception as e:
        raise CheckError(f"Failed to start online status check: {e}") from e

    link = _wait_for_online_check(device, link_id, initial_status, clock=clock, sleep=sleep)
    status = available_status(link)
    status_id = (status or {}).get("id")
    result_payload = {
        "uuid": link.get("uuid"),
        "name": link.get("name"),
        "availableStatus": status,
    }
    skipped = _force_skip_reason(link, status_id) if force else None
    if force:
        result_payload["force"] = {"requested": skipped is None, "skippedReason": skipped}
    if force and skipped is None:
        try:
            resumed = device.action("/downloadsV2/resumeLinks", [[link_id], []])
        except Exception as e:
            result_payload["force"]["requested"] = False
            raise CheckActionError(f"Failed to resume download: {e}", result_payload) from e
        if resumed is False:
            result_payload["force"]["requested"] = False
            raise CheckActionError("JDownloader did not accept the resume request", result_payload)
        try:
            result = device.downloads.force_download([link_id], [])
        except Exception as e:
            result_payload["force"]["requested"] = False
            raise CheckActionError(f"Failed to force download: {e}", result_payload) from e
        if result is False:
            result_payload["force"]["requested"] = False
            raise CheckActionError("JDownloader did not accept the force-download request", result_payload)

    return result_payload


def check_all_downloads(device):
    try:
        links = device.downloads.query_links([{"uuid": True}])
        link_ids = list(dict.fromkeys(
            link.get("uuid") for link in links if link.get("uuid") is not None
        ))
    except Exception as e:
        raise CheckError(f"Failed to query download links: {e}") from e

    if not link_ids:
        return {"started": False, "linkCount": 0}

    try:
        # Submit the whole selection in one call so JDownloader owns host-level
        # queueing, mass link checks, concurrency, and plugin-specific throttling.
        request_online_check(device, link_ids)
    except Exception as e:
        raise CheckError(f"Failed to start online status check: {e}") from e

    return {"started": True, "linkCount": len(link_ids)}


def explain_download(device, link_id):
    link = _query_download_link(device, link_id, DOWNLOAD_LINK_STATE_QUERY, WhyError)

    if link is None:
        raise WhyError(f"Download link ID not found: {link_id}")

    controller_state = None
    try:
        controller_state = device.downloadcontroller.get_current_state()
    except Exception:
        logging.getLogger(__name__).debug("Controller state unavailable", exc_info=True)

    return {
        "uuid": link.get("uuid"),
        "name": link.get("name"),
        "controllerState": controller_state,
        "diagnosis": diagnose_link(link, controller_state=controller_state),
        "status": link.get("status"),
        "advancedStatus": link.get("advancedStatus"),
        "extractionStatus": link.get("extractionStatus"),
    }


class ReplacementError(ServiceError):
    """Replacing a link failed, possibly after removal of the original."""


def _wait_for_replacement(device, job_id, *, clock, sleep):
    """Return the job's link IDs once an all-online set has stopped changing.

    ``is_collecting`` also answers False before a crawl has started, so one idle
    snapshot can hold only part of a multi-link URL. Require the same links to
    stay online and idle for a settle period.
    """
    deadline = clock() + REPLACE_TIMEOUT_SECONDS
    stable_ids, stable_since = None, None

    while True:
        idle = not device.linkgrabber.is_collecting()
        links = device.linkgrabber.query_links([{
            "uuid": True, "availability": True, "jobUUIDs": [job_id],
            "startAt": 0, "maxResults": -1,
        }])
        if not isinstance(links, list) or not all(isinstance(link, dict) for link in links):
            raise ServiceError("JDownloader returned an invalid LinkGrabber link list")
        # Ask again: the crawl may have started while the links were read.
        idle = idle and not device.linkgrabber.is_collecting()
        states = [str(link.get("availability") or "").upper() for link in links]
        now = clock()
        ids = None
        if links and idle:
            if "OFFLINE" in states:
                raise ServiceError("the replacement URL is offline")
            if all(state == "ONLINE" for state in states):
                ids = sorted(download_id(link.get("uuid")) for link in links)
        if ids is None or ids != stable_ids:
            stable_ids, stable_since = ids, now
        elif now - stable_since >= REPLACE_SETTLE_SECONDS:
            return ids
        if now >= deadline:
            raise ServiceError(
                f"the replacement was not confirmed online within {REPLACE_TIMEOUT_SECONDS:g}s"
            )
        sleep(REPLACE_POLL_INTERVAL_SECONDS)


def _describe_original(device, link_id):
    """Return the settings a replacement must inherit from the original link."""
    links = device.downloads.query_links([{"priority": True, "linkUUIDs": [link_id]}])
    link = next((item for item in links if item.get("uuid") == link_id), None)
    if link is None:
        raise ServiceError(f"Download link ID not found: {link_id}")
    package_id = link.get("packageUUID")
    if package_id is None:
        raise ServiceError("JDownloader did not report the original link's package")
    packages = device.downloads.query_packages([{"saveTo": True, "packageUUIDs": [package_id]}])
    package = next((item for item in packages if item.get("uuid") == package_id), None)
    if package is None:
        raise ServiceError("JDownloader did not return the original link's package")
    return {"packageUUID": package_id, "saveTo": package.get("saveTo"),
            "priority": link.get("priority")}


def _wait_until_queued(device, link_ids, *, clock, sleep, package_id=None):
    """An accepted move can move nothing, so look for the links in the queue.

    With ``package_id``, also require every link to be in that package.
    """
    deadline = clock() + REPLACE_QUEUE_TIMEOUT_SECONDS
    wanted = set(link_ids)
    while True:
        links = device.downloads.query_links([{"uuid": True, "startAt": 0, "maxResults": -1}])
        found = {link.get("uuid") for link in links
                 if package_id is None or link.get("packageUUID") == package_id}
        if wanted <= found:
            return
        if clock() >= deadline:
            where = "download queue" if package_id is None else "original package"
            raise ServiceError(f"the replacement did not appear in the {where}")
        sleep(REPLACE_POLL_INTERVAL_SECONDS)


def replace_download(device, link_id, url, *, clock=None, sleep=None):
    """Remove the original only after the replacement is online and queued.

    The original is removed before the replacement is started: both now share a
    directory, and two links for one file name would compete for it.

    The replacement is added to LinkGrabber without autostart, because adding a
    URL only queues a crawl: JDownloader accepts dead URLs too. It is then moved
    into the original package, so it keeps that package's name and destination,
    and takes over the original link's priority.
    """
    clock = time.monotonic if clock is None else clock
    sleep = time.sleep if sleep is None else sleep
    link_id = download_id(link_id)
    url = validate_submission_url(url)
    try:
        original = _describe_original(device, link_id)
        request = {
            "links": url, "autostart": False, "packageName": f"Rep_{link_id}",
            "assignJobID": True,
        }
        if original["saveTo"]:
            # Keeps the destination even if moving into the package fails.
            request.update(destinationFolder=original["saveTo"], overwritePackagizerRules=True)
        result = device.linkgrabber.add_links([request])
        require_accepted(result, "replacement add")
    except Exception as e:
        raise ReplacementError(
            f"Failed to add replacement for link {link_id}; original was not removed: {e}"
        ) from e
    try:
        if not isinstance(result, dict) or "id" not in result:
            raise ServiceError("JDownloader returned no add job ID, so the replacement cannot be verified")
        new_ids = _wait_for_replacement(device, download_id(result["id"]), clock=clock, sleep=sleep)
        require_accepted(device.linkgrabber.move_to_downloadlist(new_ids, []), "replacement confirm")
        _wait_until_queued(device, new_ids, clock=clock, sleep=sleep)
        package_id = original["packageUUID"]
        require_accepted(device.action("/downloadsV2/moveLinks", [new_ids, link_id, package_id]),
                         "replacement move")
        _wait_until_queued(device, new_ids, clock=clock, sleep=sleep, package_id=package_id)
        # Set DEFAULT too: a Packagizer rule may have raised the new link.
        if original["priority"] is not None:
            set_download_priority(device, original["priority"], new_ids)
    except Exception as e:
        raise ReplacementError(
            f"Original link {link_id} was not removed: {e}. The replacement may be in "
            "'jd grabber' or 'jd ls'; inspect both before retrying."
        ) from e
    try:
        remove_downloads(device, [link_id])
    except Exception as e:
        raise ReplacementError(
            f"Replacement was added, but removing original link {link_id} failed: {e}. "
            "Both entries may remain; inspect 'jd ls' and 'jd grabber' before retrying."
        ) from e
    try:
        # Start only the replacement; do not resume the rest of the queue.
        require_accepted(device.downloads.force_download(new_ids, []), "replacement start")
    except Exception as e:
        ids = " ".join(str(value) for value in new_ids)
        raise ReplacementError(
            f"Original link {link_id} was replaced, but starting the replacement failed: {e}. "
            f"Run 'jd force {ids}'."
        ) from e
