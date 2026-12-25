"""A body crawl finds new meetings and replaces a stored agenda once its minutes are published."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kuntapaatokset import cloudnc, crawl, ktweb
from kuntapaatokset.config import Municipality
from kuntapaatokset.http import Fetcher, cache_path

MUNI = Municipality(slug="test", engine="oncloudos", subdomain="example")


class FakePortal:
    """Stands in for `Fetcher`'s session: serves `pages` and records each requested URL."""

    def __init__(self):
        self.pages: dict[str, str] = {}
        self.requested: list[str] = []

    def get(self, url, timeout=None, stream=False):
        self.requested.append(url)
        resp = mock.Mock(content=self.pages[url].encode(), text=self.pages[url])
        resp.apparent_encoding = resp.encoding = "utf-8"
        return resp


class ListEngine:
    """The meetings list, one page per meeting ("<doctype>") and one page per item ("<text>")."""

    def body_page(self, muni, fetcher, body_id):
        return {"body": "Valtuusto", "meeting_ids": fetcher.get("list", force=True).split()}

    def meeting(self, muni, fetcher, meeting_id):
        return {"date": "2026-11-16", "body": "Valtuusto", "doctype": fetcher.get(f"m{meeting_id}"),
                "url": f"m{meeting_id}", "items": [{"id": f"{meeting_id}-1", "title": "Asia"}]}

    def item_url(self, muni, item):
        return item["id"]

    def item_sources(self, muni, item, read_text, read_bytes):
        return {"page": read_text(item["id"])}

    def parse_item(self, muni, sources, meeting):
        return sources["page"]


def _apply_item(item, parsed, item_url, roster, **_kw):
    item.update({"decision": parsed, "votes": []})


class RefetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for target, value in (
            ("DATA_ROOT", root / "data"),
            ("load_rosters", lambda m: {}),
            ("engine_for", lambda m: ListEngine()),
            ("apply_item", _apply_item),
        ):
            patcher = mock.patch.object(crawl, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetcher = Fetcher(cache_dir=root / "cache", min_interval=0)
        self.portal = self.fetcher._session = FakePortal()

    def crawl(self, **kw) -> dict:
        self.portal.requested.clear()
        return crawl.crawl_body(MUNI, self.fetcher, "1", **kw)

    def stored(self, meeting_id: str) -> dict:
        path = Path(self.tmp.name) / f"data/test/meetings/valtuusto/{meeting_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_minutes_replace_a_stored_agenda(self):
        self.portal.pages = {"list": "7", "m7": "Esityslista", "7-1": "ehdotus"}
        self.crawl()
        self.assertEqual(self.stored("7")["doctype"], "Esityslista")

        self.portal.pages.update({"m7": "Pöytäkirja", "7-1": "päätös"})
        summary = self.crawl()
        self.assertEqual((summary["crawled"], summary["refetched"], summary["skipped"]), (0, 1, 0))
        self.assertEqual(self.stored("7")["doctype"], "Pöytäkirja")
        self.assertEqual(self.stored("7")["items"][0]["decision"], "päätös")

        summary = self.crawl()
        self.assertEqual((summary["refetched"], summary["skipped"]), (0, 1))
        self.assertEqual(self.portal.requested, ["list"])

    def test_a_stored_meeting_of_unknown_type_is_refetched(self):
        self.portal.pages = {"list": "7", "m7": "Pöytäkirja", "7-1": "päätös"}
        self.crawl()
        path = Path(self.tmp.name) / "data/test/meetings/valtuusto/7.json"
        path.write_text(json.dumps({**self.stored("7"), "doctype": None}), encoding="utf-8")

        self.assertEqual(self.crawl()["refetched"], 1)
        self.assertEqual(self.stored("7")["doctype"], "Pöytäkirja")

    def test_a_meeting_listed_after_the_first_crawl_is_found(self):
        self.portal.pages = {"list": "7", "m7": "Pöytäkirja", "7-1": "päätös"}
        self.crawl()

        self.portal.pages.update({"list": "8 7", "m8": "Pöytäkirja", "8-1": "uusi"})
        summary = self.crawl()
        self.assertEqual((summary["crawled"], summary["skipped"]), (1, 1))
        self.assertEqual(self.stored("8")["items"][0]["decision"], "uusi")
        self.assertEqual(self.portal.requested, ["list", "m8", "8-1"])


class ListPagesBypassTheCacheTest(unittest.TestCase):
    def test_every_engine_reads_its_lists_from_the_portal(self):
        for engine, muni in (
            (crawl.OncloudosEngine(), MUNI),
            (ktweb.Engine(), Municipality(slug="t", engine="ktweb", host="example.invalid")),
            (cloudnc.Engine(), Municipality(slug="t", engine="cloudnc", host="example.invalid")),
        ):
            for call in (lambda f, e=engine, m=muni: e.bodies(m, f),
                         lambda f, e=engine, m=muni: e.body_page(m, f, "1")):
                fetcher = mock.Mock()
                fetcher.get.return_value = "<html></html>"
                call(fetcher)
                with self.subTest(engine=type(engine).__module__, call=fetcher.get.call_args):
                    fetcher.get.assert_called_once_with(mock.ANY, force=True)


class FreshFetcherTest(unittest.TestCase):
    def test_reads_past_the_cache_and_replaces_the_cached_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetcher = Fetcher(cache_dir=tmp, min_interval=0)
            portal = fetcher._session = FakePortal()
            portal.pages = {"u": "new"}
            cache_path(tmp, "u").write_text("old", encoding="utf-8")
            self.assertEqual(fetcher.get("u"), "old")
            self.assertEqual(fetcher.fresh().get("u"), "new")
            self.assertEqual(fetcher.get("u"), "new")
            self.assertEqual(portal.requested, ["u"])


if __name__ == "__main__":
    unittest.main()
