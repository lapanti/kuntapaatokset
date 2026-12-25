"""A body crawl finds new meetings and replaces a stored agenda once its minutes are published."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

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
        if url not in self.pages:
            raise requests.HTTPError(f"500 for {url}", response=mock.Mock(status_code=500))
        resp = mock.Mock(content=self.pages[url].encode(), text=self.pages[url])
        resp.apparent_encoding = resp.encoding = "utf-8"
        return resp


class ListEngine:
    """The meetings list, one page per meeting ("<doctype>", or an error page's text) and one
    page per item ("<text>")."""

    def body_page(self, muni, fetcher, body_id):
        return {"body": "Valtuusto", "meeting_ids": fetcher.get("list", force=True).split()}

    def meeting(self, muni, fetcher, meeting_id):
        page = fetcher.get(f"m{meeting_id}")
        known = page in ("Esityslista", "Pöytäkirja")
        return {"date": "2026-11-16", "body": "Valtuusto", "doctype": page if known else None,
                "url": f"m{meeting_id}",
                "items": [{"id": f"{meeting_id}-1", "title": "Asia"}] if known else []}

    def item_url(self, muni, item):
        return item["id"]

    def item_sources(self, muni, item, read_text, read_bytes):
        return {"page": read_text(item["id"])}

    def parse_item(self, muni, sources, meeting):
        return sources["page"]


def _apply_item(item, parsed, item_url, roster, **_kw):
    item.update({"decision": parsed, "votes": []})


class RefetchCase(unittest.TestCase):
    engine = ListEngine()
    muni = MUNI
    body_id, body_slug = "1", "valtuusto"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for target, value in (
            ("DATA_ROOT", root / "data"),
            ("load_rosters", lambda m: {}),
            ("engine_for", lambda m: self.engine),
            ("apply_item", _apply_item),
        ):
            patcher = mock.patch.object(crawl, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetcher = Fetcher(cache_dir=root / "cache", min_interval=0)
        self.portal = self.fetcher._session = FakePortal()

    def crawl(self, **kw) -> dict:
        self.portal.requested.clear()
        return crawl.crawl_body(self.muni, self.fetcher, self.body_id, **kw)

    def path(self, meeting_id: str) -> Path:
        return Path(self.tmp.name) / f"data/test/meetings/{self.body_slug}/{meeting_id}.json"

    def stored(self, meeting_id: str) -> dict:
        return json.loads(self.path(meeting_id).read_text(encoding="utf-8"))


class RefetchTest(RefetchCase):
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
        self.path("7").write_text(json.dumps({**self.stored("7"), "doctype": None}), encoding="utf-8")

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

    def test_a_failed_refetch_keeps_the_agenda_and_the_crawl_goes_on(self):
        for broken in (None, "Palvelussa on häiriö"):  # HTTP 500, and an error page with HTTP 200
            with self.subTest(page=broken):
                self.portal.pages = {"list": "7", "m7": "Esityslista", "7-1": "ehdotus"}
                self.crawl(force=True)
                self.portal.pages = {"list": "7 6", "m6": "Pöytäkirja", "6-1": "päätös"}
                if broken:
                    self.portal.pages["m7"] = broken
                self.path("6").unlink(missing_ok=True)

                with contextlib.redirect_stderr(io.StringIO()) as err:
                    summary = self.crawl()
                self.assertEqual((summary["crawled"], summary["refetched"]), (1, 0))
                self.assertIn("7: refetch failed, the stored agenda is kept", err.getvalue())
                self.assertEqual(self.stored("7")["items"][0]["decision"], "ehdotus")

    def test_a_new_meeting_that_fails_still_stops_the_crawl(self):
        self.portal.pages = {"list": "7"}
        with self.assertRaises(requests.HTTPError):
            self.crawl()

    def test_a_file_cut_short_is_refetched(self):
        self.portal.pages = {"list": "7", "m7": "Pöytäkirja", "7-1": "päätös"}
        self.crawl()
        self.path("7").write_text('{"id": "7", "ite', encoding="utf-8")
        self.assertEqual(self.crawl()["refetched"], 1)
        self.assertEqual(self.stored("7")["items"][0]["decision"], "päätös")


HOST = "https://refetch.invalid"
BODY = "/fi-FI/Toimielimet/Aluehallitus"


class CloudncRefetchTest(RefetchCase):
    """CloudNC publishes the minutes on the agenda's page, under a new meeting id."""

    engine = cloudnc.Engine()
    muni = Municipality(slug="test", engine="cloudnc", host="refetch.invalid")
    body_id, body_slug = "Aluehallitus", "aluehallitus"

    def publish(self, day: str, doctype: str, meeting_id: str, *, page: str | None = None):
        page = page or f"{BODY}/Kokous_{day.replace('.', '')}"
        self.portal.pages.update({
            HOST + BODY: f'<h1>Aluehallitus</h1><a href="{page}">Kokous {day}</a>',
            HOST + page: f"<h1>Aluehallitus, kokous {day}</h1><h2>{doctype}</h2>"
                         f'<a href="/fi-FI/content/1/{meeting_id}">§ 1 Asia</a>',
            f"{HOST}/fi-FI/content/1/{meeting_id}": "<html></html>",
        })

    def ids(self) -> list[str]:
        return sorted(p.stem for p in self.path("x").parent.glob("*.json"))

    def test_the_minutes_replace_the_agenda_under_their_own_id(self):
        self.publish("18.11.2026", "§ Esityslista", "13737")
        self.crawl()
        self.assertEqual(self.ids(), ["13737"])

        self.publish("18.11.2026", "Pöytäkirja", "13772")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.crawl()["refetched"], 1)
        self.assertEqual(self.ids(), ["13772"])
        self.assertEqual(self.stored("13772")["id"], "13772")
        self.assertEqual(self.stored("13772")["items"][0]["id"], "13772-1")

        self.assertEqual(self.crawl()["skipped"], 1)
        self.assertEqual(self.ids(), ["13772"])

    def test_the_agenda_goes_also_when_the_cache_is_gone(self):
        self.publish("18.11.2026", "§ Esityslista", "13737")
        self.crawl()
        for cached in self.fetcher.cache_dir.iterdir():
            cached.unlink()
        self.publish("18.11.2026", "Pöytäkirja", "13772")
        with contextlib.redirect_stderr(io.StringIO()):
            self.crawl()
        self.assertEqual(self.ids(), ["13772"])

    def test_another_meeting_on_the_same_page_is_kept(self):
        page = f"{BODY}/Kokous_1122026"  # both 11.2. and 1.12.
        self.publish("11.2.2026", "§ Esityslista", "13001", page=page)
        self.crawl()
        self.publish("1.12.2026", "Pöytäkirja", "13800", page=page)
        self.crawl()
        self.assertEqual(self.ids(), ["13001", "13800"])

    def test_a_page_cached_before_its_items_is_read_again(self):
        self.publish("18.11.2026", "Pöytäkirja", "13772")
        page = f"{HOST}{BODY}/Kokous_18112026"
        cache_path(self.fetcher.cache_dir, page).write_text("<html></html>", encoding="utf-8")
        self.crawl()
        self.assertEqual(self.ids(), ["13772"])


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
