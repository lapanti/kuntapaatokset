"""`Fetcher` returns what a cache read returns, and caches body prefixes under their own key."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kuntapaatokset.http import Fetcher, cache_path, prefix_key


class FakeResponse:
    def __init__(self, content: bytes):
        self.content = content
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"
        self.raw = mock.Mock()
        self.raw.read = lambda n, decode_content=True: content[:n]

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding)

    def raise_for_status(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fetcher = Fetcher(cache_dir=self.tmp.name, min_interval=0)

    def test_live_text_equals_cached_text(self):
        body = "<p>Esittelijä\r\nKirsi</p>".encode()
        with mock.patch.object(self.fetcher._session, "get", return_value=FakeResponse(body)):
            live = self.fetcher.get("https://example.invalid/a")
        self.assertEqual(live, self.fetcher.get("https://example.invalid/a"))
        self.assertNotIn("\r", live)

    def test_prefix_is_cached_under_its_key(self):
        url = "https://example.invalid/big.pdf"
        with mock.patch.object(self.fetcher._session, "get", return_value=FakeResponse(b"0123456789")):
            self.assertEqual(self.fetcher.get_prefix(url, 4), b"0123")
        path = cache_path(self.tmp.name, prefix_key(url, 4)).with_suffix(".bin")
        self.assertEqual(Path(path).read_bytes(), b"0123")
        self.assertFalse(cache_path(self.tmp.name, url).with_suffix(".bin").exists())


if __name__ == "__main__":
    unittest.main()
