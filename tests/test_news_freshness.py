#!/usr/bin/env python3
import importlib.util
import os
import pathlib
import tempfile
import time
import unittest
from collections import Counter
from unittest.mock import patch


ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fetch_news", ROOT / "lib" / "fetch_news.py")
fetch_news = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(fetch_news)


def item(title: str, published_ts: int, scope: str = "") -> dict:
    return {
        "title": title,
        "url": f"https://example.test/{title}",
        "summary": "summary",
        "source": "Test News",
        "author": "",
        "license": "test",
        "lang": "ja",
        "source_key": "source",
        "scope": scope,
        "published_ts": published_ts,
        "published_at": "2026-08-29T00:00:00Z",
    }


class NewsFreshnessTest(unittest.TestCase):
    def setUp(self):
        self.old_paths = (fetch_news.PAST_NEWS, fetch_news.PAST_NEWS_LINK_HASHES)
        self.old_filters = (
            fetch_news.is_low_value_news_title,
            fetch_news.is_public_interest_news_title,
        )
        fetch_news.PAST_NEWS = "/dev/null"
        fetch_news.PAST_NEWS_LINK_HASHES = "/dev/null"
        fetch_news.NEWS_MAX_AGE_HOURS = 48
        # フィルタ実装は docich 正本へ移管済み。ここでは fetch_news が
        # フィルタ結果を正しく配線することだけを合成スタブで確認する。
        fetch_news.is_low_value_news_title = lambda title: any(
            marker in title for marker in ("人気俳優", "新型スマートフォン")
        )
        fetch_news.is_public_interest_news_title = lambda title: any(
            marker in title for marker in ("中央銀行", "政府", "国会")
        )

    def tearDown(self):
        fetch_news.PAST_NEWS, fetch_news.PAST_NEWS_LINK_HASHES = self.old_paths
        (
            fetch_news.is_low_value_news_title,
            fetch_news.is_public_interest_news_title,
        ) = self.old_filters

    def test_root_env_override_wins_over_eloop_root(self):
        with patch.dict(
            os.environ,
            {"NEWS_FETCH_ROOT": "/tmp/news-runtime", "ELOOP_LIB_DIR": "/tmp/eloop-runtime"},
            clear=True,
        ):
            self.assertEqual(fetch_news._default_root_dir(), "/tmp/news-runtime")

    def test_eloop_root_is_production_fallback(self):
        with patch.dict(os.environ, {"ELOOP_LIB_DIR": "/tmp/eloop-runtime"}, clear=True):
            self.assertEqual(fetch_news._default_root_dir(), "/tmp/eloop-runtime")

    def test_soren_root_wins_over_eloop_root(self):
        with patch.dict(
            os.environ,
            {"SOREN_ROOT": "/tmp/soren-runtime", "ELOOP_LIB_DIR": "/tmp/eloop-runtime"},
            clear=True,
        ):
            self.assertEqual(fetch_news._default_root_dir(), "/tmp/soren-runtime")

    def test_rejects_stale_and_unknown_dates(self):
        now = int(time.time())
        source_key = next(source["key"] for source in fetch_news.SOURCES if not source["key"].startswith("google_news_"))
        candidates, stats = fetch_news.dedupe_candidates({
            source_key: [
                item("fresh", now - 2 * 3600),
                item("last-year", now - 365 * 24 * 3600),
                item("unknown-date", 0),
            ]
        })

        self.assertEqual([entry["title"] for entry in candidates[source_key]], ["fresh"])
        self.assertEqual(stats["overall"]["passed"], 1)
        self.assertEqual(stats["overall"]["stale_published_at"], 1)
        self.assertEqual(stats["overall"]["missing_published_at"], 1)

    def test_google_news_sources_include_japanese_and_english_feeds(self):
        google_sources = [source for source in fetch_news.SOURCES if source["key"].startswith("google_news_")]
        self.assertEqual(
            {source["key"] for source in google_sources},
            {
                "google_news_jp_society",
                "google_news_jp_politics",
                "google_news_jp_business",
                "google_news_jp_world",
                "google_news_world_en",
                "google_news_business_en",
            },
        )
        self.assertTrue(all("news.google.com/rss" in source["url"] for source in google_sources))
        english = [source for source in google_sources if source["key"].endswith("_en")]
        self.assertTrue(all(source["scope"] == "overseas" for source in english))

    def test_sources_have_unique_keys_urls_and_explicit_scope(self):
        keys = [source["key"] for source in fetch_news.SOURCES]
        urls = [source["url"] for source in fetch_news.SOURCES]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(urls), len(set(urls)))
        for source in fetch_news.SOURCES:
            self.assertIn(source.get("scope"), {"domestic", "overseas"}, source["key"])
            self.assertTrue(source.get("lang"), source["key"])

    def test_overseas_sources_outnumber_domestic_sources(self):
        counts = Counter(source["scope"] for source in fetch_news.SOURCES)
        self.assertGreater(counts["overseas"], counts["domestic"])
        keys = {source["key"] for source in fetch_news.SOURCES}
        self.assertTrue(
            {
                "bbc_world",
                "guardian_world",
                "nyt_world",
                "npr_world",
                "france24_world",
                "dw_world",
            }
            <= keys
        )

    def test_render_meta_keeps_source_scope(self):
        meta = fetch_news.render_meta([item("overseas story", int(time.time()), scope="overseas")])
        self.assertEqual(meta["overseas story"]["scope"], "overseas")

    def test_english_google_topic_feed_bypasses_the_japanese_public_interest_gate(self):
        now = int(time.time())
        title = "Houthi strikes show the Yemeni rebels' growing strength"
        world_key = "google_news_world_en"
        world_candidates, _ = fetch_news.dedupe_candidates({world_key: [item(title, now)]})
        self.assertEqual([entry["title"] for entry in world_candidates[world_key]], [title])

        jp_key = "google_news_jp_world"
        jp_candidates, _ = fetch_news.dedupe_candidates({jp_key: [item(title, now)]})
        self.assertNotIn(jp_key, jp_candidates)

    def test_rejects_low_value_entertainment_and_product_titles(self):
        now = int(time.time())
        source_key = fetch_news.SOURCES[0]["key"]
        candidates, stats = fetch_news.dedupe_candidates({
            source_key: [
                item("政府が子育て支援法案を国会に提出", now),
                item("人気俳優が主演する新ドラマを発表", now - 1),
                item("新型スマートフォンを発売、実機レビュー", now - 2),
            ]
        })

        self.assertEqual(
            [entry["title"] for entry in candidates[source_key]],
            ["政府が子育て支援法案を国会に提出"],
        )
        self.assertEqual(stats["overall"]["low_value_topic"], 2)

    def test_google_news_requires_public_interest_signal(self):
        now = int(time.time())
        source_key = fetch_news.SOURCES[0]["key"]
        candidates, stats = fetch_news.dedupe_candidates({
            source_key: [
                item("中央銀行が政策金利を据え置き", now),
                item("人気ブランドのきれいめリュックが話題", now - 1),
            ]
        })

        self.assertEqual(
            [entry["title"] for entry in candidates[source_key]],
            ["中央銀行が政策金利を据え置き"],
        )
        self.assertEqual(stats["overall"]["outside_public_affairs"], 1)

    def test_fetch_does_not_mark_every_candidate_as_read(self):
        attrs = {
            name: getattr(fetch_news, name)
            for name in (
                "TMP_DIR", "TMP_HISTORY_DIR", "TMP_STATE_DIR", "OUTFILE", "META_OUTFILE",
                "PAST_NEWS", "PAST_NEWS_LINK_HASHES", "LAST_NEWS_CACHE",
                "LAST_NEWS_META_CACHE", "FETCH_STATUS_FILE", "SOURCES", "fetch_source_items",
            )
        }
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                history = root / "history"
                state = root / "state"
                fetch_news.TMP_DIR = str(root)
                fetch_news.TMP_HISTORY_DIR = str(history)
                fetch_news.TMP_STATE_DIR = str(state)
                fetch_news.OUTFILE = str(root / "news.txt")
                fetch_news.META_OUTFILE = str(root / "news_meta.json")
                fetch_news.PAST_NEWS = str(history / "past_news_read.txt")
                fetch_news.PAST_NEWS_LINK_HASHES = str(history / "past_news_url_hashes.txt")
                fetch_news.LAST_NEWS_CACHE = str(state / ".news_last_success.txt")
                fetch_news.LAST_NEWS_META_CACHE = str(state / ".news_last_success_meta.json")
                fetch_news.FETCH_STATUS_FILE = str(state / ".news_fetch_status.json")
                fetch_news.SOURCES = [{"key": "source"}]
                fetch_news.fetch_source_items = lambda _source: [item("not-yet-read", int(time.time()))]

                self.assertEqual(fetch_news.main(), 0)
                self.assertTrue(pathlib.Path(fetch_news.OUTFILE).is_file())
                self.assertFalse(pathlib.Path(fetch_news.PAST_NEWS).exists())
                self.assertFalse(pathlib.Path(fetch_news.PAST_NEWS_LINK_HASHES).exists())
        finally:
            for name, value in attrs.items():
                setattr(fetch_news, name, value)


if __name__ == "__main__":
    unittest.main()
