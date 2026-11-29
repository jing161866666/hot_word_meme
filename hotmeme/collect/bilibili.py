from __future__ import annotations

import logging
from urllib.parse import quote

from ..config import Config
from ..http import HttpClient
from .base import make_item

log = logging.getLogger(__name__)

HOTWORD_URL = "https://s.search.bilibili.com/main/hotword"
RANKING_URL = "https://api.bilibili.com/x/web-interface/ranking/v2"
POPULAR_URL = "https://api.bilibili.com/x/web-interface/popular"
SERIES_URL = "https://api.bilibili.com/x/web-interface/popular/series/list"
SERIES_ONE_URL = "https://api.bilibili.com/x/web-interface/popular/series/one"
REFERER = "https://www.bilibili.com/"


def _common_headers() -> dict[str, str]:
    return {"Referer": REFERER, "Accept": "application/json, text/plain, */*"}


def collect(client: HttpClient, cfg: Config) -> list[dict]:
    items: list[dict] = []
    pages = int(cfg.get("collect.platforms.bilibili.popular_pages", 3) or 3)
    include_ranking = bool(cfg.get("collect.platforms.bilibili.include_ranking", True))

    # 1) 搜索热词
    try:
        data = client.get_json(HOTWORD_URL, headers=_common_headers())
        for idx, entry in enumerate(data.get("list") or [], start=1):
            word = (entry.get("show_name") or entry.get("keyword") or "").strip()
            if not word:
                continue
            item = make_item(
                "bilibili",
                word,
                "https://search.bilibili.com/all?keyword=" + quote(word),
                item_id=f"bili-hotword:{entry.get('hot_id') or idx}",
                hot_value=entry.get("heat_score"),
                rank=entry.get("pos") or idx,
                board="B站搜索热词",
                extra={"goto_type": entry.get("goto_type"), "word_type": entry.get("word_type")},
            )
            if item:
                items.append(item)
    except Exception as exc:
        log.warning("B站热词抓取失败: %s", exc)

    # 2) 全站排行榜
    if include_ranking:
        try:
            data = client.get_json(RANKING_URL, params={"rid": "0", "type": "all"}, headers=_common_headers())
            for idx, video in enumerate((data.get("data") or {}).get("list") or [], start=1):
                bvid = video.get("bvid") or ""
                item = make_item(
                    "bilibili",
                    video.get("title") or "",
                    f"https://www.bilibili.com/video/{bvid}" if bvid else "",
                    item_id=f"bili-rank:{bvid or idx}",
                    author=((video.get("owner") or {}).get("name") or ""),
                    hot_value=((video.get("stat") or {}).get("view") or 0),
                    rank=idx,
                    board="B站全站排行榜",
                    published_at=str(video.get("pubdate") or ""),
                )
                if item:
                    items.append(item)
        except Exception as exc:
            log.warning("B站排行榜抓取失败: %s", exc)

    # 3) 每周必看（标题梗密度高）
    try:
        series = client.get_json(SERIES_URL, headers=_common_headers()).get("data") or {}
        numbers = series.get("list") or []
        if numbers:
            number = numbers[0].get("number")
            data = client.get_json(
                SERIES_ONE_URL, params={"number": str(number)}, headers=_common_headers()
            )
            for idx, video in enumerate((data.get("data") or {}).get("list") or [], start=1):
                bvid = video.get("bvid") or ""
                item = make_item(
                    "bilibili",
                    video.get("title") or "",
                    f"https://www.bilibili.com/video/{bvid}" if bvid else "",
                    item_id=f"bili-series:{bvid or idx}",
                    author=((video.get("owner") or {}).get("name") or ""),
                    hot_value=((video.get("stat") or {}).get("view") or 0),
                    rank=idx,
                    board="B站每周必看",
                    published_at=str(video.get("pubdate") or ""),
                )
                if item:
                    items.append(item)
    except Exception as exc:
        log.warning("B站每周必看抓取失败: %s", exc)

    # 4) 热门视频
    for page in range(1, pages + 1):
        try:
            data = client.get_json(
                POPULAR_URL, params={"ps": "20", "pn": str(page)}, headers=_common_headers()
            )
            for idx, video in enumerate((data.get("data") or {}).get("list") or [], start=1):
                bvid = video.get("bvid") or ""
                item = make_item(
                    "bilibili",
                    video.get("title") or "",
                    f"https://www.bilibili.com/video/{bvid}" if bvid else "",
                    item_id=f"bili-popular:{bvid or page * 100 + idx}",
                    author=((video.get("owner") or {}).get("name") or ""),
                    hot_value=((video.get("stat") or {}).get("view") or 0),
                    rank=(page - 1) * 20 + idx,
                    board="B站热门",
                    published_at=str(video.get("pubdate") or ""),
                )
                if item:
                    items.append(item)
        except Exception as exc:
            log.warning("B站热门第 %s 页抓取失败: %s", page, exc)

    log.info("B站抓取 %s 条", len(items))
    return items
