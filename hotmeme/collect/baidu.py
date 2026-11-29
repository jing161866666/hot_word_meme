from __future__ import annotations

import logging

from ..config import Config
from ..http import HttpClient
from .base import make_item

log = logging.getLogger(__name__)

BOARD_URL = "https://top.baidu.com/api/board"
BOARD_PAGE = "https://top.baidu.com/board?tab=realtime"


def collect(client: HttpClient, cfg: Config) -> list[dict]:
    """百度热搜榜（实时）。"""
    data = client.get_json(
        BOARD_URL,
        params={"platform": "wise", "tab": "realtime"},
        headers={"Referer": BOARD_PAGE, "Accept": "application/json"},
    )
    cards = (data.get("data") or {}).get("cards") or []
    items: list[dict] = []
    rank = 0
    for card in cards:
        for group in card.get("content") or []:
            for entry in group.get("content") or []:
                word = (entry.get("word") or "").strip()
                if not word:
                    continue
                rank += 1
                hot = entry.get("hotScore")
                try:
                    hot_value = float(hot) if hot not in (None, "") else None
                except (TypeError, ValueError):
                    hot_value = None
                item = make_item(
                    "baidu",
                    word,
                    entry.get("url") or "",
                    item_id=f"baidu:{entry.get('index') or rank}:{word}",
                    author="",
                    hot_value=hot_value,
                    rank=int(entry.get("index") or rank),
                    board="百度热搜",
                    extra={"isTop": entry.get("isTop"), "hotTag": entry.get("hotTag")},
                )
                if item:
                    items.append(item)
    log.info("百度热搜抓取 %s 条", len(items))
    return items
