from __future__ import annotations

import logging
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from .http import HttpClient

log = logging.getLogger(__name__)

BASE = "https://tophub.today/n/{}"


def parse_hot_value(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r"([\d.]+)\s*(亿|万|w|W)?", str(text))
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "亿":
        num *= 100_000_000
    elif unit in ("万", "w"):
        num *= 10_000
    return num


def fetch_node(client: HttpClient, node_id: str, limit: int = 50) -> list[dict]:
    """抓取今日热榜的某个榜单节点（服务端渲染的 table 结构）。"""
    html_text = client.get_text(
        BASE.format(node_id),
        headers={"Referer": "https://tophub.today/", "Accept": "text/html,application/xhtml+xml"},
    )
    soup = BeautifulSoup(html_text, "lxml")
    rows: list[dict] = []
    for tr in soup.select("table.table tr"):
        cells = tr.find_all("td")
        if len(cells) < 2:
            continue
        link = tr.find("a")
        if not link:
            continue
        title = link.get_text(" ", strip=True)
        if not title or len(title) < 2:
            continue
        rank_text = cells[0].get_text(" ", strip=True).rstrip(".")
        try:
            rank = int(rank_text)
        except ValueError:
            rank = len(rows) + 1
        hot_text = cells[2].get_text(" ", strip=True) if len(cells) > 2 else ""
        rows.append(
            {
                "rank": rank,
                "title": title,
                "url": link.get("href") or "",
                "hot_value": parse_hot_value(hot_text),
                "hot_text": hot_text,
            }
        )
        if len(rows) >= limit:
            break
    if not rows:
        log.warning("今日热榜节点 %s 未解析到数据", node_id)
    return rows


def search_url(keyword: str) -> str:
    return "https://www.xiaohongshu.com/search_result?keyword=" + quote(keyword)
