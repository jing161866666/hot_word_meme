from __future__ import annotations

import logging

from .. import bing, tophub
from ..config import Config
from ..http import HttpClient, parse_cookie_header
from .base import make_item

log = logging.getLogger(__name__)

# 官方接口需要登录态 + 请求签名，这里做“尽力而为”的尝试；
# 失败时自动降级为今日热榜镜像（默认，免登录）。
OFFICIAL_ENDPOINTS = (
    "https://edith.xiaohongshu.com/api/sns/web/v1/search/hot_list",
    "https://www.xiaohongshu.com/api/sns/v1/search/hot_list",
)


def _clean_title(title: str) -> str:
    title = title.strip()
    title = title.replace(" - 小红书", "").replace("_小红书", "")
    if "你的生活兴趣社区" in title or title in ("小红书", "小红书官网"):
        return ""
    return title


def _from_official(client: HttpClient, cookie: str) -> list[dict]:
    headers = {
        "Referer": "https://www.xiaohongshu.com/",
        "Origin": "https://www.xiaohongshu.com",
        "Accept": "application/json, text/plain, */*",
    }
    last_error: Exception | None = None
    for url in OFFICIAL_ENDPOINTS:
        try:
            data = client.get_json(url, headers=headers, cookies=parse_cookie_header(cookie))
            rows = (data.get("data") or {}).get("items") or (data.get("data") or {}).get("queries") or []
            items: list[dict] = []
            for idx, entry in enumerate(rows, start=1):
                if isinstance(entry, str):
                    word, link = entry, ""
                else:
                    word = entry.get("title") or entry.get("name") or entry.get("query") or ""
                    link = entry.get("link") or entry.get("url") or ""
                word = _clean_title(word)
                if not word:
                    continue
                item = make_item(
                    "xiaohongshu",
                    word,
                    link,
                    item_id=f"xhs-hot:{idx}:{word}",
                    rank=idx,
                    board="小红书热搜(官方)",
                )
                if item:
                    items.append(item)
            if items:
                return items
        except Exception as exc:
            last_error = exc
    if last_error:
        raise last_error
    return []


def _from_tophub(client: HttpClient, cfg: Config) -> list[dict]:
    node = str(cfg.get("collect.platforms.xiaohongshu.tophub_node", "L4MdA5ldxD"))
    rows = tophub.fetch_node(client, node, limit=50)
    items: list[dict] = []
    for row in rows:
        item = make_item(
            "xiaohongshu",
            _clean_title(row["title"]),
            row["url"] or tophub.search_url(row["title"]),
            item_id=f"xhs-tophub:{row['rank']}:{row['title']}",
            hot_value=row["hot_value"],
            rank=row["rank"],
            board="小红书热榜",
            extra={"hot_text": row.get("hot_text", "")},
        )
        if item:
            items.append(item)
    return items


def _from_bing(client: HttpClient, cfg: Config) -> list[dict]:
    queries = list(cfg.get("collect.platforms.xiaohongshu.queries", []) or [])
    for kw in cfg.get("collect.platforms.xiaohongshu.seed_keywords", []) or []:
        queries.append(f"小红书 {kw} 热词")
    if not queries:
        queries = ["小红书 热梗", "小红书 热词"]
    items: list[dict] = []
    seen: set[str] = set()
    for query in queries:
        for row in bing.search(client, query, pages=1, delay=float(cfg.get("collect.delay", 1.2))):
            url = row.get("url") or ""
            title = _clean_title(row.get("title") or "")
            if "xiaohongshu.com" not in url and "小红书" not in title:
                continue
            if url in seen:
                continue
            seen.add(url)
            item = make_item(
                "xiaohongshu",
                title,
                url,
                item_id=f"xhs-bing:{url}",
                board="小红书(必应索引)",
                extra={"snippet": row.get("snippet", "")[:200]},
            )
            if item:
                items.append(item)
    return items


def collect(client: HttpClient, cfg: Config) -> list[dict]:
    mode = str(cfg.get("collect.platforms.xiaohongshu.mode", "tophub")).lower()
    cookie = cfg.cookie("xiaohongshu")

    if mode == "official" and cookie:
        try:
            items = _from_official(client, cookie)
            if items:
                log.info("小红书（官方接口）抓取 %s 条", len(items))
                return items
        except Exception as exc:
            log.warning("小红书官方接口失败，降级到热榜镜像: %s", exc)

    try:
        items = _from_tophub(client, cfg)
        if items:
            log.info("小红书（今日热榜镜像）抓取 %s 条", len(items))
            return items
    except Exception as exc:
        log.warning("小红书热榜镜像失败: %s", exc)

    items = _from_bing(client, cfg)
    log.info("小红书（必应索引兜底）抓取 %s 条", len(items))
    return items
