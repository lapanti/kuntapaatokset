"""Polite HTTP fetcher: fixed User-Agent, rate limiting, and on-disk response cache.

The oncloudos portal is public, but crawl gently — one request at a time with a minimum
interval between requests, and cache every response so re-runs and re-parses hit disk
instead of the server.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import requests

DEFAULT_USER_AGENT = (
    "kuntapaatokset/0.1 (municipal-decision research; contact: lauri@laurilavanti.fi)"
)


class Fetcher:
    def __init__(
        self,
        cache_dir: str | Path = ".cache",
        user_agent: str = DEFAULT_USER_AGENT,
        min_interval: float = 1.0,
        timeout: int = 30,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self.timeout = timeout
        self._last_request = 0.0
        self._session = requests.Session()
        self._session.headers["User-Agent"] = user_agent

    def _cache_path(self, url: str) -> Path:
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.html"

    def get(self, url: str, *, force: bool = False) -> str:
        """Return the response body for `url`, from cache unless `force` is set."""
        cached = self._cache_path(url)
        if cached.exists() and not force:
            return cached.read_text(encoding="utf-8")

        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        resp = self._session.get(url, timeout=self.timeout)
        self._last_request = time.monotonic()
        resp.raise_for_status()
        # oncloudos serves latin-1/utf-8 inconsistently; requests' apparent_encoding is
        # more reliable than the declared charset for these pages.
        resp.encoding = resp.apparent_encoding or resp.encoding
        text = resp.text
        cached.write_text(text, encoding="utf-8")
        return text

    def get_bytes(self, url: str, *, force: bool = False) -> bytes:
        """Return raw response bytes for `url` (for binary downloads like ZIPs)."""
        cached = self._cache_path(url).with_suffix(".bin")
        if cached.exists() and not force:
            return cached.read_bytes()

        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        resp = self._session.get(url, timeout=self.timeout)
        self._last_request = time.monotonic()
        resp.raise_for_status()
        cached.write_bytes(resp.content)
        return resp.content
