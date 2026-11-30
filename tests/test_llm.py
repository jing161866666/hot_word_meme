from __future__ import annotations

import copy
import json
import unittest

from hotmeme.config import DEFAULTS, Config
from hotmeme.llm import LLMClient, LLMError, _extract_json, review_candidates, segment_titles
from hotmeme.store import Store


def row(term: str, score: float = 0.5, titles: list[str] | None = None) -> dict:
    return {
        "week": "2026-W49",
        "term": term,
        "score": score,
        "freq": 2,
        "doc_freq": 2,
        "platform_count": 1,
        "platforms": '["bilibili"]',
        "novelty": 1.0,
        "burst": 2.0,
        "cohesion": 0.3,
        "sample_titles": json.dumps(titles or [f"{term}是什么梗"], ensure_ascii=False),
        "example_count": 0,
        "is_fallback": 0,
        "created_at": "2026-11-30T00:00:00",
    }


class FakeClient:
    def review(self, items):
        out = []
        for item in items:
            term = item["term"]
            if term == "city不city":
                out.append({"term": term, "keep": True, "confidence": 0.95, "corrected": None, "reason": "热梗"})
            elif term == "不city":
                out.append(
                    {"term": term, "keep": True, "confidence": 0.9, "corrected": "city不city", "reason": "分词纠错"}
                )
            else:
                out.append(
                    {"term": term, "keep": False, "confidence": 0.9, "corrected": None, "reason": "普通词"}
                )
        return out


class LLMReviewTest(unittest.TestCase):
    def setUp(self):
        data = copy.deepcopy(DEFAULTS)
        data["llm"]["enabled"] = True
        data["llm"]["min_confidence"] = 0.6
        self.cfg = Config(data, ".")

    def test_extract_json_from_fence(self):
        self.assertEqual(_extract_json('```json\n[{"term": "x"}]\n```'), [{"term": "x"}])
        self.assertEqual(_extract_json('前言 [{"term": "y"}] 后记'), [{"term": "y"}])

    def test_review_keeps_meme_and_corrects_segmentation(self):
        rows = [row("city不city", 0.7), row("不city", 0.6, ["被city不city洗脑了"]), row("短剧", 0.8)]
        kept = review_candidates(self.cfg, rows, client=FakeClient())
        terms = [r["term"] for r in kept]
        self.assertIn("city不city", terms)
        self.assertNotIn("短剧", terms)
        self.assertEqual(terms.count("city不city"), 1)

    def test_on_error_keep(self):
        class Broken:
            def review(self, items):
                raise RuntimeError("timeout")

        rows = [row("city不city")]
        kept = review_candidates(self.cfg, rows, client=Broken())
        self.assertEqual(len(kept), 1)

    def test_on_error_drop(self):
        class Broken:
            def review(self, items):
                raise RuntimeError("timeout")

        self.cfg.set("llm.on_error", "drop")
        kept = review_candidates(self.cfg, [row("city不city")], client=Broken())
        self.assertEqual(kept, [])

    def test_missing_key_raises(self):
        data = copy.deepcopy(DEFAULTS)
        data["llm"]["api_key"] = ""
        data["llm"]["api_key_env"] = "__NOT_SET__"
        cfg = Config(data, ".")
        with self.assertRaises(LLMError):
            LLMClient(cfg)

    def test_segment_filters_sentence_fragments(self):
        class FakeSegmenter:
            def segment(self, rows):
                return [{"id": 0, "terms": ["飞学", "想要一个深圳", "暖到离谱", "belike"]}]

        items = [{"platform": "bilibili", "item_id": "1", "title": "飞学是什么梗"}]
        cfg = copy.deepcopy(DEFAULTS)
        mapping = segment_titles(Config(cfg, "."), items, client=FakeSegmenter())
        self.assertEqual(mapping[("bilibili", "1")], ["飞学", "belike"])

    def test_segment_stores_only_llm_terms(self):
        import tempfile
        from pathlib import Path

        class FakeSegmenter:
            def segment(self, rows):
                return [{"id": 0, "terms": ["飞学"]}, {"id": 1, "terms": ["短剧"]}]

        tmp = tempfile.TemporaryDirectory()
        store = Store(Path(tmp.name) / "t.db")
        try:
            store.upsert_items(
                [
                    {
                        "platform": "bilibili", "item_id": "1", "board": "", "title": "飞学",
                        "url": "", "author": "", "hot_value": 1.0, "rank": 1,
                        "published_at": "", "collected_at": "2026-11-30T08:00:00",
                        "run_date": "2026-11-30", "extra": None,
                    },
                    {
                        "platform": "weibo", "item_id": "2", "board": "", "title": "短剧",
                        "url": "", "author": "", "hot_value": 1.0, "rank": 1,
                        "published_at": "", "collected_at": "2026-11-30T08:00:00",
                        "run_date": "2026-11-30", "extra": None,
                    },
                ]
            )
            from hotmeme.llm import extract_terms_for_date

            count = extract_terms_for_date(
                Config(copy.deepcopy(DEFAULTS), "."), store, "2026-11-30", client=FakeSegmenter()
            )
            self.assertEqual(count, 2)
            rows = store.llm_terms_between("2026-11-30", "2026-12-01")
            self.assertEqual({r["term"] for r in rows}, {"飞学", "短剧"})
        finally:
            store.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
