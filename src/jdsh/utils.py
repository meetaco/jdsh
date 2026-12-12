from datetime import datetime
import re
import unicodedata
from typing import Optional

from .stats import Number, known_nonnegative

# Match 7-bit and 8-bit ANSI/VT escape sequences:
# OSC (BEL, 7-bit ST ESC\, or 8-bit ST \x9c), CSI, DCS/SOS/PM/APC, and 2-byte ESC.
_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c)?"
    r"|\x1b[@-Z\\-_]"
)


def _is_unsafe_char(ch: str) -> bool:
    code = ord(ch)
    if code < 32 or 127 <= code <= 159:
        return True
    return unicodedata.category(ch) == "Cf"


def sanitize_terminal_text(value: object, *, keep_newlines: bool = True) -> str:
    """Strip ANSI/OSC/CSI escape sequences, C0/C1 controls, and BiDi/format chars."""
    text = _ANSI_ESCAPE_RE.sub("", str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if keep_newlines:
        out = []
        for ch in text:
            if ch == "\n":
                out.append("\n")
            elif ch == "\t":
                out.append(" ")
            elif not _is_unsafe_char(ch):
                out.append(ch)
        return "".join(out)
    out = []
    for ch in text:
        if ch in ("\n", "\t"):
            out.append(" ")
        elif not _is_unsafe_char(ch):
            out.append(ch)
    return "".join(out)


def human_size(bytes_val: Optional[Number]) -> str:
    bytes_val = known_nonnegative(bytes_val)
    if bytes_val is None:
        return "null"
    if bytes_val == 0:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB"]:
        if bytes_val < 1024:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024
    return f"{bytes_val:.2f} TB"

def human_eta(seconds: Optional[Number]) -> str:
    """Preserve the existing dash for zero or unknown ETA; bytes retain zero."""
    seconds = known_nonnegative(seconds)
    if seconds is None or seconds == 0:
        return "-"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m}m"
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def human_percent(percent: Optional[float], precision: int = 0) -> str:
    if percent is None:
        return "-"
    if percent < 100:
        percent = min(percent, 100 - 10 ** -precision)
    return f"{percent:.{precision}f}%"


def human_timestamp(timestamp: Optional[Number]) -> str:
    """Format JD's epoch milliseconds in local time, including its UTC offset."""
    timestamp = known_nonnegative(timestamp)
    if timestamp is None or timestamp == 0:
        return "-"
    try:
        date = datetime.fromtimestamp(timestamp / 1000).astimezone()
    except (OverflowError, OSError, ValueError):
        return "-"
    return date.isoformat(sep=" ", timespec="seconds")
