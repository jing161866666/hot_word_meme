from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hotmeme.analyze import build_candidates, build_daily_terms, parse_week
from hotmeme.config import DEFAULTS, Config
from hotmeme.store import Store


def make_config(root: Path) -> Config:
    import copy

    data = copy.deepcopy(DEFAULTS)
    data["analysis"].update({"top_candidates": 10, "min_freq": 1, "min_doc_freq": 1})
    data["paths"] = {"db": str(root / "t.db"), "export_dir": str(root / "exports"), "log_dir": str(root / "logs")}
    return Config(data, root)


def add_item(store: Store, platform: str, title: str, run_date: str, hot: float = 1000, board: str = "") -> None:
    store.upsert_items(
        [
            {
                "platform": platform,
                "item_id": f"{platform}:{abs(hash(title))}",
                "board": board,
                "title": title,
                "url": "",
                "author": "",
                "hot_value": hot,
                "rank": 1,
                "published_at": "",
                "collected_at": f"{run_date}T08:00:00",
                "run_date": run_date,
                "extra": None,
            }
        ]
    )


class AnalyzeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.store = Store(self.root / "t.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_week_parse(self):
        start, end = parse_week("2026-W48")
        self.assertEqual(start.isoformat(), "2026-11-23")
        self.assertEqual(end.isoformat(), "2026-11-30")

    def test_daily_terms(self):
        add_item(self.store, "weibo", "今天你city不city啊", "2026-11-25")
        add_item(self.store, "bilibili", "city不city到底是什么梗", "2026-11-25")
        rows = build_daily_terms(self.store, "2026-11-25", self.cfg)
        self.assertTrue(rows)
        terms = {r["term"] for r in rows}
        self.assertTrue({"city", "city不city"} & terms)

    def test_candidates_keep_meme_drop_news(self):
        for i, title in enumerate(
            [
                "被city不city洗脑了",
                "city不city啊好上头",
                "今天你city不city",
            ]
        ):
            add_item(self.store, "bilibili" if i % 2 == 0 else "weibo", title, "2026-11-25")
        for title in ["2026国考报名人数创新高", "国考笔试难度引热议", "国考成绩公布"]:
            add_item(self.store, "baidu", title, "2026-11-25")

        rows = build_candidates(self.store, "2026-W48", self.cfg)
        terms = [r["term"] for r in rows]
        self.assertIn("city不city", terms)
        self.assertNotIn("国考", terms)
        top = rows[0]
        self.assertEqual(top["week"], "2026-W48")
        self.assertGreater(top["score"], 0)
        self.assertIn("platforms", top)

    def test_empty_week(self):
        self.assertEqual(build_candidates(self.store, "2026-W01", self.cfg), [])


if __name__ == "__main__":
    unittest.main()
