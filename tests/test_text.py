from __future__ import annotations

import unittest

from hotmeme.text import (
    canonical,
    clean_text,
    discover_ngrams,
    is_valid_term,
    meme_score,
    segments,
    tokenize,
)


class TextTest(unittest.TestCase):
    def test_clean_text(self):
        raw = '<em class="keyword">city不city</em> 是什么梗？@小明 #话题# https://x.com/a'
        cleaned = clean_text(raw)
        self.assertNotIn("<", cleaned)
        self.assertNotIn("@", cleaned)
        self.assertNotIn("http", cleaned)
        self.assertIn("city不city", cleaned)
        self.assertIn("话题", cleaned)

    def test_segments(self):
        self.assertEqual(segments("city不city 松弛感！"), ["city不city", "松弛感"])

    def test_canonical(self):
        self.assertEqual(canonical("“City 不 City”"), "city不city")

    def test_discover_ngrams(self):
        titles = [
            "今天你city不city啊",
            "city不city到底是什么梗",
            "被city不city洗脑了",
            "city不city啊好上头",
            "完全不懂city不city",
        ]
        rows = discover_ngrams(titles, min_freq=2, min_len=2, max_len=12)
        terms = [r["term"] for r in rows]
        self.assertIn("city不city", terms)
        hit = next(r for r in rows if r["term"] == "city不city")
        self.assertGreater(hit["pmi"], 0)
        self.assertGreaterEqual(hit["freq"], 5)

    def test_stopwords_and_edges(self):
        self.assertFalse(is_valid_term("婚礼"))
        self.assertFalse(is_valid_term("首次"))
        self.assertFalse(is_valid_term("古诗词里的"))
        self.assertFalse(is_valid_term("个充电"))
        self.assertTrue(is_valid_term("松弛感"))
        self.assertTrue(is_valid_term("belike"))

    def test_tokenize(self):
        tokens = tokenize("大学生开始主动戒手机，网友：真的破防了")
        self.assertIn("大学生", tokens)
        self.assertIn("破防", tokens)

    def test_meme_score(self):
        self.assertGreater(meme_score("松弛感"), 0)
        self.assertGreater(meme_score("belike"), 0)
        self.assertEqual(meme_score("国考"), 0)


if __name__ == "__main__":
    unittest.main()
