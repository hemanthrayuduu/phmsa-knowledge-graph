"""The one place the snapshot tools read the web: a GET that is gentle on the servers."""

from __future__ import annotations

import gzip
import time
import urllib.error
import urllib.request

USER_AGENT = "phmsa-knowledge-graph snapshot tool"
PAUSE = 1.0  # seconds before a request; each retry after a 429 or 5xx doubles it
TIMEOUT = 60  # seconds a server may take to answer


class FetchFailed(Exception):
    def __init__(self, url: str, status: int):
        super().__init__(f"{url}: HTTP {status}")
        self.url = url
        self.status = status


def http_get(url: str, tries: int = 4) -> bytes:
    """The body of `url`. A 429 or 5xx is tried again after a longer wait; any other failure raises FetchFailed."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    status = 0
    for attempt in range(tries):
        time.sleep(PAUSE * 2**attempt)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                body = response.read()
                gzipped = response.headers.get("Content-Encoding") == "gzip"
            return gzip.decompress(body) if gzipped else body
        except urllib.error.HTTPError as error:
            if error.code != 429 and error.code < 500:
                raise FetchFailed(url, error.code) from error
            status = error.code
    raise FetchFailed(url, status)
