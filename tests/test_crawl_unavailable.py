"""An agenda item whose page the portal does not publish (HTTP 404) must not abort the crawl."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from kuntapaatokset import crawl
from kuntapaatokset.config import Municipality

MUNI = Municipality(slug="test", engine="cloudnc", host="example.invalid")


def _http_error(status: int) -> requests.HTTPError:
    resp = requests.Response()
    resp.status_code = status
    resp.url = "https://example.invalid/fi-FI/Toimielimet/X/Kokous_1/Salassa(1)"
    return requests.HTTPError(f"{status}", response=resp)


class FakeEngine:
    def __init__(self, status: int):
        self.status = status

    def meeting(self, muni, fetcher, meeting_id):
        return {"date": "2024-08-21", "body": "Jaosto", "url": "u",
                "items": [{"id": "1-1", "title": "Salassa pidettävä"}]}

    def item_url(self, muni, item):
        return f"https://example.invalid/content/{item['id']}"

    def item_sources(self, muni, item, read_text, read_bytes):
        raise _http_error(self.status)


class UnavailableItemTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target, value in (("DATA_ROOT", Path(self.tmp.name)), ("load_rosters", lambda m: {})):
            patcher = mock.patch.object(crawl, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetcher = mock.Mock(cache_dir=self.tmp.name)

    def test_404_item_is_recorded_and_the_meeting_written(self):
        with mock.patch.object(crawl, "engine_for", lambda m: FakeEngine(404)):
            meeting = crawl.crawl_meeting(MUNI, self.fetcher, "7", body="Jaosto")
        (item,) = meeting["items"]
        self.assertEqual(item["unavailable"], "HTTP 404")
        self.assertEqual(item["votes"], [])
        written = json.loads((Path(self.tmp.name) / "test/meetings/jaosto/7.json").read_text())
        self.assertEqual(written["items"][0]["unavailable"], "HTTP 404")

    def test_other_http_errors_still_raise(self):
        with mock.patch.object(crawl, "engine_for", lambda m: FakeEngine(500)):
            with self.assertRaises(requests.HTTPError):
                crawl.crawl_meeting(MUNI, self.fetcher, "7", body="Jaosto")


if __name__ == "__main__":
    unittest.main()
