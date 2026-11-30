from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from hotmeme.config import DEFAULTS, Config
from hotmeme.pipeline import run_daily_report
from hotmeme.store import Store


def make_config(root: Path) -> Config:
    data = copy.deepcopy(DEFAULTS)
    data["paths"] = {
        "db": str(root / "t.db"),
        "export_dir": str(root / "exports"),
        "log_dir": str(root / "logs"),
    }
    return Config(data, root)


def add_item(store: Store, platform: str, title: str, run_date: str) -> None:
    store.upsert_items(
        [
            {
                "platform": platform,
                "item_id": f"{platform}:{abs(hash(title))}",
                "board": "测试榜",
                "title": title,
                "url": "",
                "author": "",
                "hot_value": 1000.0,
                "rank": 1,
                "published_at": "",
                "collected_at": f"{run_date}T08:00:00",
                "run_date": run_date,
                "extra": None,
            }
        ]
    )


class DailyReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.cfg.ensure_dirs()
        self.store = Store(self.root / "t.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_daily_refresh_creates_current_week_report(self):
        add_item(self.store, "bilibili", "被city不city洗脑了", "2026-11-25")
        add_item(self.store, "weibo", "city不city啊好上头", "2026-11-25")

        result = run_daily_report(self.cfg, self.store, run_date="2026-11-25")

        self.assertEqual(result["week"], "2026-W48")
        path = Path(result["path"])
        self.assertTrue(path.exists())
        self.assertGreaterEqual(result["candidates"], 1)

        wb = load_workbook(path)
        self.assertIn("每日更新中", str(wb["概览"]["A2"].value))
        self.assertEqual(wb["热梗用例"].max_row, 1)  # 每日刷新不检索用例

        # 重复刷新不会报错，仍然只有一份本周文件
        result2 = run_daily_report(self.cfg, self.store, run_date="2026-11-25")
        self.assertEqual(result["path"], result2["path"])


if __name__ == "__main__":
    unittest.main()
