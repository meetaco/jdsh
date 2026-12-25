import logging
import time
from types import MappingProxyType

from myjdapi import Myjdapi
from . import config
from .diagnostics import is_controller_active
from .stats import partition_links
from .errors import JDConnectionError, ServiceError, StatsError, require_accepted


COMPACT_LINK_STATE_QUERY = {
    "name": True,
    "bytesLoaded": True,
    "bytesTotal": True,
    "running": True,
    "status": True,
    "finished": True,
    "enabled": True,
    "skipped": True,
    "uuid": True,
}

# The ordinary list view needs enough state to answer the common operational
# question "why is this link not downloading?" and display completion time,
# without paying for URL/added-date fields.
LIST_LINK_STATE_QUERY = {
    **COMPACT_LINK_STATE_QUERY,
    "advancedStatus": True,
    "extractionStatus": True,
    "host": True,
    "priority": True,
    "finishedDate": True,
}

# Keep diagnostic output broad, but deliberately omit the upstream `password`
# field so `jd ls -d` and `jd show --json` do not expose download credentials.
DOWNLOAD_LINK_STATE_QUERY = {
    **LIST_LINK_STATE_QUERY,
    "speed": True,
    "eta": True,
    "url": True,
    "addedDate": True,
    "comment": True,
}

# Keep availability refreshes narrow: jd check only needs the fields required
# to identify the link and read advancedStatus.AvailableStatus.
CHECK_LINK_STATE_QUERY = {
    "name": True,
    "uuid": True,
    "finished": True,
    "running": True,
    "advancedStatus": True,
}

# JDownloader's PackageQueryStorable.FULL fields. Package queries do not expose
# the link password field, so the full package diagnostic surface is safe to use.
DOWNLOAD_PACKAGE_STATE_QUERY = {
    "bytesLoaded": True,
    "bytesTotal": True,
    "childCount": True,
    "comment": True,
    "enabled": True,
    "eta": True,
    "finished": True,
    "hosts": True,
    "priority": True,
    "running": True,
    "saveTo": True,
    "speed": True,
    "status": True,
}

# Keep the same order as JDownloader's UrlDisplayType enum.
DOWNLOAD_URL_DISPLAY_TYPES = ("CUSTOM", "REFERRER", "ORIGIN", "CONTAINER", "CONTENT")

# Static status needs completion flags, without the TUI's queued-link selection.
STATUS_LINK_STATE_QUERY = MappingProxyType({
    "name": True,
    "bytesLoaded": True,
    "bytesTotal": True,
    "speed": True,
    "running": True,
    "eta": True,
    "status": True,
    "finished": True,
})

# The official CrawledLinkQuery has no packageUUID boolean flag.
# LinkCollectorAPIImplV2.toStorable always sets packageUUID in its response.
# https://my.jdownloader.org/developers/ (CrawledLinkQuery / CrawledLink)
GRABBER_LINK_STATE_QUERY = MappingProxyType({
    "name": True,
    "uuid": True,
    "host": True,
    "enabled": True,
    "availability": True,
    "startAt": 0,
    "maxResults": -1,
})

# Keep the high-frequency TUI poll limited to fields it actually renders.
# Diagnostic-only fields such as advancedStatus remain available to `jd ls -d`
# without paying their construction/payload cost on every TUI refresh.
TUI_LINK_STATE_QUERY = {
    "uuid": True,
    "startAt": 0,
    "maxResults": -1,
    "name": True,
    "bytesLoaded": True,
    "bytesTotal": True,
    "speed": True,
    "running": True,
    "eta": True,
    "status": True,
    "finished": True,
    "enabled": True,
}


# Finished entries can pile up (move-completed keeps them), and the API cannot
# filter them out. Above this count the TUI polls only the unfinished link IDs,
# re-reading the whole list when links are added or removed, and periodically to
# notice changes that keep the structure (such as resetting a finished link).
LARGE_FINISHED_COUNT = 200
FULL_POLL_SECONDS = 10.0


def get_download_urls(device, link_ids, package_ids=()):
    """Return the raw getDownloadUrls response for every URL display type."""
    # SelectionInfoUtils.getURLs stops at the first matching type for each link,
    # so querying all types in one call would only return the highest-priority
    # match. Query each type separately to preserve all URL views JDownloader can
    # expose. The outer keys are the requested types; if JDownloader's optional
    # UseUrlOrderForMyJD setting is enabled, JDownloader may override that request.
    link_ids = list(link_ids)
    package_ids = list(package_ids)
    responses = {}
    for url_type in DOWNLOAD_URL_DISPLAY_TYPES:
        responses[url_type] = device.action(
            "/downloadsV2/getDownloadUrls",
            [link_ids, package_ids, [url_type]],
        )
    return responses


def start_online_status_check(device, link_ids, package_ids=()):
    """Force JDownloader to re-check the selected download links asynchronously."""
    return device.action(
        "/downloadsV2/startOnlineStatusCheck",
        [list(link_ids), list(package_ids)],
    )


class JDClient:
    clock = staticmethod(time.monotonic)
    # (unfinished link IDs, structure counter, expiry) while polling narrowly.
    _narrow = None

    def __init__(self, settings=None, api=None):
        self.settings = config.Settings() if settings is None else settings
        self.api = Myjdapi() if api is None else api
        self.api.set_app_key(config.APP_KEY)
        self.device = None

    def connect(self):
        if not self.settings.allow_insecure_remote and not config.is_loopback_host(self.settings.host):
            raise JDConnectionError(
                f"Refusing unencrypted, unauthenticated connection to non-loopback host "
                f"{self.settings.host!r}. Forward the port over SSH/VPN to localhost, or set "
                f"'ALLOW_INSECURE_REMOTE = true' in [settings] (e.g. ~/.config/jdsh/jdsh.conf) "
                f"to explicitly opt in."
            )
        try:
            if not self.api.direct_connect(
                self.settings.host, self.settings.port, timeout=self.settings.timeout
            ):
                raise ConnectionError("direct connection was not established")
            self.device = self.api.get_device()
            self._narrow = None
            return self.device
        except Exception as e:
            raise JDConnectionError(f"Failed to connect to {self.settings.host}:{self.settings.port}: {e}") from e

    def fetch_stats(self):
        """Return the state, running links, and the other unfinished links.

        The last list includes disabled links, marked ``enabled: False``, so
        the dashboard can list them on request.
        """
        try:
            state = self.device.downloadcontroller.get_current_state()

            links = self._query_tui_links()

            running_links, _ = partition_links(links)
            queued_links = [
                link if link.get("enabled") else {**link, "enabled": False}
                for link in links
                if not link.get("finished") and not link.get("running")
            ]

            return state, running_links, queued_links
        except Exception as e:
            raise StatsError(f"Failed to fetch download status: {e}") from e

    def _structure_counter(self, known):
        """Return the download list's change counter, or None if unavailable.

        This only serves an optimisation, so a failure falls back to full reads.
        """
        try:
            result = self.device.action("/downloadsV2/getStructureChangeCounter", [known])
        except Exception:
            logging.getLogger(__name__).debug("Structure counter unavailable", exc_info=True)
            return None
        if not isinstance(result, int) or isinstance(result, bool):
            return None
        return known if result == -1 else result

    def _query_tui_links(self):
        counter = None
        if self._narrow is not None:
            link_ids, known, expires = self._narrow
            counter = self._structure_counter(known)
            if counter == known and self.clock() < expires:
                if not link_ids:
                    return []  # An empty ID filter would mean "all links".
                return self.device.downloads.query_links(
                    [dict(TUI_LINK_STATE_QUERY, linkUUIDs=link_ids)]
                )
        first = self._narrow is None
        self._narrow = None
        links = self.device.downloads.query_links([TUI_LINK_STATE_QUERY.copy()])
        unfinished = [link.get("uuid") for link in links if not link.get("finished")]
        if len(links) - len(unfinished) > LARGE_FINISHED_COUNT and None not in unfinished:
            # A counter read before the query cannot miss a later change. On the
            # first narrow poll there is none, so -1 forces one more full read.
            if first:
                counter = -1
            if counter is not None:
                self._narrow = (unfinished, counter, self.clock() + FULL_POLL_SECONDS)
        return links

    def toggle_state(self, current_state):
        action = "stop" if is_controller_active(current_state) else "start"
        try:
            if action == "stop":
                require_accepted(self.device.downloadcontroller.stop_downloads(), action)
            else:
                # JD ignores a start while paused; unpausing is a no-op otherwise.
                require_accepted(self.device.downloadcontroller.pause_downloads(False), "unpause")
                require_accepted(self.device.downloadcontroller.start_downloads(), action)
        except Exception as e:
            raise ServiceError(f"Failed to {action} downloads: {e}") from e
