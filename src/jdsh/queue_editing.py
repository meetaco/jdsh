"""Move, unskip, stop-mark and LinkGrabber editing requests; no terminal output."""

from .download_selection import download_id, select_downloads
from .errors import ServiceError, require_accepted

DOWNLOADS = "downloadsV2"
GRABBER = "linkgrabberv2"


def _request(device, namespace, method, params, operation):
    require_accepted(device.action(f"/{namespace}/{method}", params), operation)


def set_grabber_enabled(device, enabled, link_ids=(), package_ids=()):
    selection = select_downloads(link_ids, package_ids)
    _request(device, GRABBER, "setEnabled",
             [enabled, list(selection.link_ids), list(selection.package_ids)],
             "enable" if enabled else "disable")
    return selection


def _rows(device, namespace, method, id_key, ids):
    """Return ``{uuid: row}`` for the IDs that exist."""
    query = {id_key: list(ids), "startAt": 0, "maxResults": -1}
    if method == "queryLinks":
        query["uuid"] = True
    rows = device.action(f"/{namespace}/{method}", [query])
    if not isinstance(rows, list):
        raise ServiceError("JDownloader returned an invalid list")
    return {row.get("uuid"): row for row in rows if row.get("uuid") in ids}


def _require_ids(found, ids, kind):
    missing = [str(value) for value in ids if value not in found]
    if missing:
        raise ServiceError(f"{kind} ID not found: {', '.join(missing)}")


def move_links(device, link_ids, package_id, *, after=None, grabber=False):
    """Move links into a package, after ``after`` or to its top.

    JDownloader ignores unknown IDs, and treats an unknown ``after`` as "top",
    so every ID is checked first.
    """
    namespace = GRABBER if grabber else DOWNLOADS
    links = list(dict.fromkeys(download_id(value) for value in link_ids))
    package_id = download_id(package_id)
    after = None if after is None else download_id(after)
    if not links:
        raise ValueError("at least one link ID is required")
    if after in links:
        raise ValueError("--after cannot be one of the links being moved")
    wanted = links if after is None else [*links, after]
    found = _rows(device, namespace, "queryLinks", "linkUUIDs", wanted)
    _require_ids(found, wanted, "link")
    _require_ids(_rows(device, namespace, "queryPackages", "packageUUIDs", [package_id]),
                 [package_id], "package")
    if after is not None and found[after].get("packageUUID") != package_id:
        raise ServiceError(f"link {after} is not in package {package_id}")
    _request(device, namespace, "moveLinks", [links, -1 if after is None else after, package_id], "move")
    return links


def move_packages(device, package_ids, *, after=None, grabber=False):
    """Move packages after the ``after`` package, or to the top of the list."""
    namespace = GRABBER if grabber else DOWNLOADS
    packages = list(dict.fromkeys(download_id(value) for value in package_ids))
    after = None if after is None else download_id(after)
    if not packages:
        raise ValueError("at least one package ID is required")
    if after in packages:
        raise ValueError("--after cannot be one of the packages being moved")
    wanted = packages if after is None else [*packages, after]
    _require_ids(_rows(device, namespace, "queryPackages", "packageUUIDs", wanted), wanted, "package")
    _request(device, namespace, "movePackages", [packages, -1 if after is None else after], "move")
    return packages


def unskip(device, link_ids=(), package_ids=()):
    selection = select_downloads(link_ids, package_ids)
    # JDownloader's interface names packageIds first, but its implementation
    # reads the first array as link IDs; the call is positional, so that wins.
    _request(device, DOWNLOADS, "unskip",
             [list(selection.link_ids), list(selection.package_ids), None], "unskip")
    return selection


def stop_mark(device):
    """Return the stop mark as ``{"state": none|set|hidden, "link": record}``."""
    mark = device.action("/downloadsV2/getStopMark", [])
    if not isinstance(mark, int) or isinstance(mark, bool):
        raise ServiceError("JDownloader returned an invalid stop mark")
    if mark == -1:
        return {"state": "none", "link": None}
    link = device.action("/downloadsV2/getStopMarkedLink", [])
    if not link:
        # JD also reports a mark that is not a single link, such as a package.
        return {"state": "hidden" if mark == 0 else "set", "link": None}
    return {"state": "set", "link": {"uuid": link.get("uuid"), "name": link.get("name")}}


def set_stop_mark(device, link_id):
    link_id = download_id(link_id)
    _require_ids(_rows(device, DOWNLOADS, "queryLinks", "linkUUIDs", [link_id]), [link_id], "link")
    _request(device, DOWNLOADS, "setStopMark", [link_id, -1], "stop mark")


def clear_stop_mark(device):
    _request(device, DOWNLOADS, "removeStopMark", [], "stop mark removal")
