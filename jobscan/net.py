"""HTTP helpers: one place for headers, retries and LinkedIn back-off."""

from __future__ import annotations

import gzip
import json
import random
import sys
import time
import urllib.error
import urllib.request
import zlib

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class Response:
    def __init__(self, status: int, text: str, url: str):
        self.status = status
        self.text = text
        self.url = url

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self):
        return json.loads(self.text)


def _decode(raw: bytes, encoding: str | None) -> str:
    if encoding == "gzip":
        raw = gzip.decompress(raw)
    elif encoding == "deflate":
        raw = zlib.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def request(
    url: str,
    *,
    headers: dict | None = None,
    data: bytes | dict | None = None,
    timeout: float = 30,
    retries: int = 2,
    backoff: float = 30,
    quiet: bool = False,
) -> Response:
    """GET (or POST when data is given). Retries on 429/5xx/network errors.

    Returns a Response even for 4xx so callers can tell "not found" from
    "unreachable"; status 0 means the request never got an answer.
    """
    hdrs = {"User-Agent": UA, "Accept-Encoding": "gzip, deflate", "Accept-Language": "en-US,en;q=0.9"}
    if headers:
        hdrs.update(headers)
    body = None
    if isinstance(data, dict):
        body = json.dumps(data).encode()
        hdrs.setdefault("Content-Type", "application/json")
    elif data is not None:
        body = data
    last = Response(0, "", url)
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return Response(r.status, _decode(r.read(), r.headers.get("Content-Encoding")), r.geturl())
        except urllib.error.HTTPError as e:
            try:
                text = _decode(e.read(), e.headers.get("Content-Encoding"))
            except Exception:
                text = ""
            last = Response(e.code, text, url)
            if e.code not in (429, 500, 502, 503, 504):
                return last
        except Exception as e:  # network error, timeout, TLS
            last = Response(0, str(e), url)
        if attempt < retries:
            wait = backoff * (attempt + 1) + random.uniform(0, 5)
            if not quiet:
                print(f"  .. {last.status or 'no answer'} on {url[:90]}, retrying in {wait:.0f}s", file=sys.stderr)
            time.sleep(wait)
    return last


class Throttle:
    """Keeps a minimum spacing between requests to one host."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self._last = 0.0

    def wait(self):
        gap = self.seconds + random.uniform(0, self.seconds * 0.5)
        now = time.monotonic()
        if now - self._last < gap:
            time.sleep(gap - (now - self._last))
        self._last = time.monotonic()
