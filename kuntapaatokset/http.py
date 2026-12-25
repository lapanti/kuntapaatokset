"""Polite HTTP fetcher: fixed User-Agent, rate limiting, and on-disk response cache.

The oncloudos portal is public, but crawl gently — one request at a time with a minimum
interval between requests, and cache every response so re-runs and re-parses hit disk
instead of the server.
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import requests

# The charset the document declares about itself, read from the raw bytes before decoding.
_META_CHARSET_RE = re.compile(rb"""charset=["']?\s*([A-Za-z0-9_-]+)""", re.IGNORECASE)

DEFAULT_USER_AGENT = (
    "kuntapaatokset/0.1 (municipal-decision research; contact: lauri@laurilavanti.fi)"
)


def cache_path(cache_dir: str | Path, url: str) -> Path:
    """Where `url`'s cached response body lives.

    The single source of truth for the cache key. Offline readers (the `reparse` backfill)
    must resolve a URL to its cached page exactly the way `Fetcher` stored it — a duplicated
    sha1 that normalizes the URL differently would miss silently rather than error.
    """
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return Path(cache_dir) / f"{key}.html"


def _pick_encoding(body: bytes, apparent: str | None, declared: str | None) -> str:
    """The encoding to decode `body` with.

    oncloudos serves latin-1 and utf-8 inconsistently, so this used to trust requests'
    `apparent_encoding` unconditionally. On the pages that declare ISO-8859-1 chardet guesses
    `mac_roman` instead, which decodes `Päätös` as `P‰‰tˆs` — the page's own declaration is
    right there in the bytes and is the more reliable signal, so prefer it.
    """
    m = _META_CHARSET_RE.search(body[:2048])
    if m:
        charset = m.group(1).decode("ascii", "ignore").lower()
        if charset in ("iso-8859-1", "latin-1", "latin1", "iso8859-1"):
            return "iso-8859-1"
        # KTweb (Vantaa) declares windows-1252; chardet reads its Finnish as something else.
        if charset in ("windows-1252", "cp1252"):
            return "cp1252"
    return apparent or declared or "utf-8"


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
        return cache_path(self.cache_dir, url)

    def fresh(self) -> FreshFetcher:
        """This fetcher with the cache bypassed on read. Responses are still cached."""
        return FreshFetcher(self)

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
        resp.encoding = _pick_encoding(resp.content, resp.apparent_encoding, resp.encoding)
        cached.write_text(resp.text, encoding="utf-8")
        # Return what a cache read returns (universal newlines), so a live crawl and an
        # offline `reparse` of the same page produce the same record.
        return cached.read_text(encoding="utf-8")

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

    def get_prefix(self, url: str, nbytes: int, *, force: bool = False) -> bytes:
        """The first `nbytes` of the response body, the rest left unread.

        For a large file whose opening pages are all that is needed (Vantaa's Kooste PDF,
        which bundles every attachment) when the server answers no Range request. Cached under
        `prefix_key(url, nbytes)`, so the offline readers find it with their usual `.bin` lookup.
        """
        cached = self._cache_path(prefix_key(url, nbytes)).with_suffix(".bin")
        if cached.exists() and not force:
            return cached.read_bytes()

        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        with self._session.get(url, timeout=self.timeout, stream=True) as resp:
            self._last_request = time.monotonic()
            resp.raise_for_status()
            data = resp.raw.read(nbytes, decode_content=True)
        cached.write_bytes(data)
        return data


class FreshFetcher:
    """A `Fetcher` whose every read goes to the network, for a page known to have changed.

    A view rather than a second `Fetcher`: the wrapped one makes the requests, so both share its
    rate limit, and what this one fetches replaces the cached copy.
    """

    def __init__(self, fetcher: Fetcher) -> None:
        self._fetcher = fetcher
        self.cache_dir = fetcher.cache_dir

    def get(self, url: str, *, force: bool = True) -> str:
        return self._fetcher.get(url, force=True)

    def get_bytes(self, url: str, *, force: bool = True) -> bytes:
        return self._fetcher.get_bytes(url, force=True)

    def get_prefix(self, url: str, nbytes: int, *, force: bool = True) -> bytes:
        return self._fetcher.get_prefix(url, nbytes, force=True)


def cached_bytes(cache_dir: str | Path, url: str) -> bytes | None:
    """The bytes `Fetcher.get_bytes` (or `get_prefix`, by its key) stored for `url`; None on a miss."""
    path = cache_path(cache_dir, url).with_suffix(".bin")
    return path.read_bytes() if path.exists() else None


def prefix_key(url: str, nbytes: int) -> str:
    """The cache key of a body prefix: the URL with a fragment the server never sees."""
    return f"{url}#prefix={nbytes}"
