from __future__ import annotations

import logging
import re
import time
from urllib.parse import quote

from bs4 import BeautifulSoup

from .http import HttpClient

log = logging.getLogger(__name__)


def search(client: HttpClient, query: str, pages: int = 1, delay: float = 1.2) -> list[dict]:
    """360 搜索（so.com）结果，作为必应不足时的补充。"""
    out: list[dict] = []
    for page in range(1, pages + 1):
        url = "https://www.so.com/s?q=" + quote(query) + (f"&pn={page}" if page > 1 else "")
        try:
            html_text = client.get_text(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                    "Referer": "https://www.so.com/",
                },
            )
        except Exception as exc:
            log.warning("360 检索失败 query=%s: %s", query, exc)
            break
        soup = BeautifulSoup(html_text, "lxml")
        blocks = soup.select("li.res-list")
        if not blocks:
            break
        for li in blocks:
            a = li.select_one("h3 a") or li.select_one("a")
            if not a:
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            href = a.get("href") or ""
            if not title or not href.startswith("http"):
                continue
            desc = li.select_one(".res-desc") or li.select_one("p")
            snippet = re.sub(r"\s+", " ", desc.get_text(" ", strip=True)) if desc else ""
            out.append({"title": title, "url": href, "snippet": snippet})
        time.sleep(delay)
    return out
