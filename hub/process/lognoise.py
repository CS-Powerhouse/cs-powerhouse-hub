"""Tell a service's heartbeat apart from the things it actually said.

Every supervised service here is polled on its own health endpoint every few
seconds, and every one of them writes an access-log line for it. The result is
that a log is mostly the hub talking to itself: `cs-powerhouse.log` reached
**3.4 MB of which almost every line is `GET /health 200 OK`**, and the handful
of lines that say what the service did are buried thousands deep.

So this module answers one question -- is this line the heartbeat? -- and two
things use the answer. The log viewer hides them by default, so opening a log
shows what happened rather than that it was alive. And the pruner deletes them
from files nothing is holding open, so the disk stops filling with them.

**Matching is conservative on purpose.** A line that is not recognised is
kept. Under-filtering leaves some noise on screen, which is the state of
affairs already; over-filtering silently deletes the one line that explained
an outage, and nothing on screen would say it had. Every pattern here must
match a probe request *and* a success-or-client-error status, so a health
endpoint returning 500 is never treated as routine -- that is the log line
most worth keeping in the whole file.
"""

from __future__ import annotations

import re

# Paths a probe hits. The hub's own manifests use these, and they are the
# conventional set besides. A service whose health path is something else
# keeps its noise, which is the safe direction to be wrong in.
PROBE_PATHS = ("/health", "/healthz", "/livez", "/readyz", "/ping", "/status",
               "/health/", "/api/health", "/-/health")

# Status codes that make a request routine. A 5xx on the health endpoint is
# the opposite of noise, and a 404 means the probe is pointed at a path the
# service does not serve -- which is why a service like that reads as
# "not answering", and is exactly the line that explains it.
_ROUTINE_STATUS = re.compile(r"\b(2\d\d|30[0-9])\b")

# uvicorn / starlette:
#   INFO:     127.0.0.1:53088 - "GET /health HTTP/1.1" 200 OK
_UVICORN = re.compile(
    r'^INFO:\s+\S+\s+-\s+"(?:GET|HEAD)\s+(?P<path>\S+)\s+HTTP/[\d.]+"\s+(?P<status>\d{3})')

# werkzeug / flask, and node's common-log middlewares:
#   127.0.0.1 - - [27/Aug/2026 11:36:56] "GET /health HTTP/1.1" 200 -
_COMMON = re.compile(
    r'^\S+\s+-\s+\S*\s*\[[^\]]+\]\s+"(?:GET|HEAD)\s+(?P<path>\S+)\s+HTTP/[\d.]+"\s+(?P<status>\d{3})')

# python http.server / wsgiref, which spreads one request over three lines:
#   [Thu Aug 27 10:02:48 2026] 127.0.0.1:60795 Accepted
#   [Thu Aug 27 10:02:48 2026] 127.0.0.1:60795 [200]: GET /health
#   [Thu Aug 27 10:02:48 2026] 127.0.0.1:60795 Closing
_WSGIREF = re.compile(
    r'^\[[^\]]+\]\s+\S+\s+\[(?P<status>\d{3})\]:\s+(?:GET|HEAD)\s+(?P<path>\S+)')
# The bookkeeping either side of it says nothing on its own, whatever the
# request was -- so it goes with the request rather than being kept as the
# only surviving trace of a heartbeat.
_WSGIREF_BOOKKEEPING = re.compile(r'^\[[^\]]+\]\s+\S+\s+(?:Accepted|Closing)\s*$')

_ACCESS_PATTERNS = (_UVICORN, _COMMON, _WSGIREF)


def _is_probe_path(path: str | None) -> bool:
    """Does this request target a health endpoint?

    The query string is dropped before comparing -- `/health?full=1` is the
    same request -- and the match is exact rather than a prefix, so
    `/healthcheck-results` (a page a service might really serve) is not
    mistaken for the probe hitting `/health`.
    """
    clean = str(path or "").split("?", 1)[0].split("#", 1)[0]
    return clean.lower() in PROBE_PATHS


def is_noise(line: str | None) -> bool:
    """Is this line a health probe that told us nothing?

    False for anything unrecognised, anything with a non-routine status, and
    anything aimed at a path that is not a probe endpoint.
    """
    text = str(line or "").strip()
    if not text:
        return False
    if _WSGIREF_BOOKKEEPING.match(text):
        return True
    for pattern in _ACCESS_PATTERNS:
        match = pattern.match(text)
        if not match:
            continue
        if not _is_probe_path(match.group("path")):
            return False
        return bool(_ROUTINE_STATUS.fullmatch(match.group("status")))
    return False


def strip(text: str | None) -> tuple[str, int]:
    """Drop the heartbeat lines from a block of log text.

    Returns `(kept_text, dropped_count)`. The count is reported rather than
    swallowed: a viewer that hides 4,000 lines without saying so is lying
    about what the log contains, and the number is also the honest measure of
    how much of a service's output is the hub talking to itself.
    """
    kept, dropped = [], 0
    for line in str(text or "").splitlines(keepends=True):
        if is_noise(line):
            dropped += 1
        else:
            kept.append(line)
    return "".join(kept), dropped
