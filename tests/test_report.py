from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from hotmeme.config import DEFAULTS, Config
from hotmeme.report import build_report
from hotmeme.store import Store


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        data = copy.deepcopy(DEFAULTS)
        data["paths"] = {
            "db": str(self.root / "t.db"),
            "export_dir": str(self.root / "exports"),
            "log_dir": str(self.root / "logs"),
        }
        self.cfg = Config(data, self.root)
        self.cfg.ensure_dirs()
        self.store = Store(self.root / "t.db")
        self.store.upsert_items(
            [
                {
                    "platform": "weibo",
                    "item_id": "1",
                    "board": "微博热搜",
                    "title": "今天你city不city啊",
                    "url": "https://weibo.com/1",
                    "author": "",
                    "hot_value": 100.0,
                    "rank": 1,
                    "published_at": "",
                    "collected_at": "2026-11-25T08:00:00",
                    "run_date": "2026-11-25",
                    "extra": '{"snippet": "网友：太city了"}',
                }
            ]
        )
        self.store.replace_candidates(
            "2026-W48",
            [
                {
                    "week": "2026-W48",
                    "term": "city不city",
                    "score": 0.6,
                    "freq": 5,
                    "doc_freq": 5,
                    "platform_count": 2,
                    "platforms": '["weibo", "bilibili"]',
                    "novelty": 1.0,
                    "burst": 2.0,
                    "cohesion": 0.5,
                    "sample_titles": '["今天你city不city"]',
                    "example_count": 1,
                    "is_fallback": 0,
                    "created_at": "2026-11-29T00:00:00",
                }
            ],
        )
        self.store.replace_examples(
            "2026-W48",
            "city不city",
            [
                {
                    "week": "2026-W48",
                    "term": "city不city",
                    "source": "B站",
                    "title": "city不city是什么梗",
                    "snippet": "网友：太city了",
                    "url": "https://www.bilibili.com/video/BV1xx",
                    "author": "up",
                    "published_at": "2026-11-25",
                    "fetched_at": "2026-11-29T00:00:00",
                }
            ],
        )

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_build_report(self):
        path = build_report(self.store, "2026-W48", self.cfg)
        self.assertTrue(path.exists())
        wb = load_workbook(path)
        self.assertEqual(wb.sheetnames, ["概览", "候选热梗", "词条上下文", "热梗用例", "每日新词", "每日热词", "抓取日志"])
        self.assertEqual(wb["候选热梗"]["C2"].value, "city不city")
        self.assertIn("city不city", str(wb["候选热梗"]["P2"].value))
        self.assertIn("今天你city不city", str(wb["词条上下文"]["E2"].value))
        self.assertEqual(wb["热梗用例"]["B2"].value, "city不city")
        self.assertIsNone(wb["热梗用例"]["F2"].value)
        self.assertEqual(wb["热梗用例"]["G2"].hyperlink.target, "https://www.bilibili.com/video/BV1xx")


if __name__ == "__main__":
    unittest.main()
