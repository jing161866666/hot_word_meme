from __future__ import annotations

import unittest

from hotmeme.bing import parse_results


HTML = """
<html><body><ol id="b_results">
<li class="b_algo"><h2><a href="https://example.com/a">city不city 是什么梗</a></h2>
<div class="b_caption"><p>网友：这也太city了。</p></div></li>
<li class="b_algo"><h2><a href="https://example.com/b">第二篇</a></h2><p>没有关键词的摘要</p></li>
</ol></body></html>
"""


class BingParseTest(unittest.TestCase):
    def test_parse_results(self):
        rows = parse_results(HTML)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "city不city 是什么梗")
        self.assertEqual(rows[0]["url"], "https://example.com/a")
        self.assertIn("city", rows[0]["snippet"])

    def test_parse_empty(self):
        self.assertEqual(parse_results("<html><body>无结果</body></html>"), [])


if __name__ == "__main__":
    unittest.main()
