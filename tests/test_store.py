from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hotmeme.store import Store


def item(platform: str, item_id: str, title: str, run_date: str = "2026-11-25") -> dict:
    return {
        "platform": platform,
        "item_id": item_id,
        "board": "测试榜",
        "title": title,
        "url": "https://example.com",
        "author": "tester",
        "hot_value": 100.0,
        "rank": 1,
        "published_at": "",
        "collected_at": f"{run_date}T08:00:00",
        "run_date": run_date,
        "extra": None,
    }


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_upsert_is_idempotent(self):
        self.store.upsert_items([item("weibo", "1", "今天你city不city")])
        self.store.upsert_items([item("weibo", "1", "今天你city不city")])
        rows = self.store.items_between("2026-11-25", "2026-11-26")
        self.assertEqual(len(rows), 1)

    def test_daily_terms_replace(self):
        self.store.replace_daily_terms(
            "2026-11-25", [{"run_date": "2026-11-25", "platform": "weibo", "term": "梗", "freq": 1, "doc_freq": 1, "weight": 1.0}]
        )
        self.store.replace_daily_terms(
            "2026-11-25", [{"run_date": "2026-11-25", "platform": "weibo", "term": "city", "freq": 2, "doc_freq": 2, "weight": 2.0}]
        )
        rows = self.store.daily_terms_between("2026-11-25", "2026-11-26")
        self.assertEqual([r["term"] for r in rows], ["city"])

    def test_candidates_and_examples_prune(self):
        rows = [
            {
                "week": "2026-W48",
                "term": "city不city",
                "score": 0.5,
                "freq": 3,
                "doc_freq": 3,
                "platform_count": 2,
                "platforms": '["weibo", "bilibili"]',
                "novelty": 1.0,
                "burst": 2.0,
                "cohesion": 0.4,
                "sample_titles": "[]",
                "example_count": 0,
                "is_fallback": 0,
                "created_at": "2026-11-29T00:00:00",
            }
        ]
        self.store.replace_candidates("2026-W48", rows)
        self.assertEqual(len(self.store.get_candidates("2026-W48")), 1)

        self.store.replace_examples(
            "2026-W48",
            "city不city",
            [
                {
                    "week": "2026-W48",
                    "term": "city不city",
                    "source": "B站",
                    "title": "测试",
                    "snippet": "测试",
                    "url": "https://example.com/1",
                    "author": "",
                    "published_at": "",
                    "fetched_at": "2026-11-29T00:00:00",
                }
            ],
        )
        self.assertEqual(len(self.store.get_examples("2026-W48")), 1)
        self.store.delete_examples_except("2026-W48", ["别的词"])
        self.assertEqual(len(self.store.get_examples("2026-W48")), 0)


if __name__ == "__main__":
    unittest.main()
