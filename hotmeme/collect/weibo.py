from __future__ import annotations

import logging
import re
from urllib.parse import quote

from .. import tophub
from ..config import Config
from ..http import HttpClient, parse_cookie_header
from .base import make_item

log = logging.getLogger(__name__)

OFFICIAL_URL = "https://weibo.com/ajax/side/hotSearch"
MIRROR_URL = "https://api.codelife.cc/api/top/list"
MIRROR_ID = "KqndgxeLl9"  # 微博热搜


def _parse_hot_value(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r"([\d.]+)\s*(亿|万)?", str(text))
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "亿":
        num *= 100_000_000
    elif unit == "万":
        num *= 10_000
    return num


def _from_official(client: HttpClient, cookie: str) -> list[dict]:
    data = client.get_json(
        OFFICIAL_URL,
        headers={"Referer": "https://weibo.com/", "Accept": "application/json"},
        cookies=parse_cookie_header(cookie),
    )
    realtime = ((data.get("data") or {}).get("realtime")) or []
    items: list[dict] = []
    for idx, entry in enumerate(realtime, start=1):
        word = (entry.get("word") or entry.get("note") or "").strip()
        if not word:
            continue
        rank = int(entry.get("rank") or idx)
        item = make_item(
            "weibo",
            word,
            "https://s.weibo.com/weibo?q=" + quote(f"#{word}#"),
            item_id=f"weibo:{rank}:{entry.get('word_scheme') or word}",
            hot_value=entry.get("num") or entry.get("raw_hot"),
            rank=rank,
            board="微博热搜",
            extra={"label": entry.get("label_name"), "is_ad": entry.get("is_ad")},
        )
        if item:
            items.append(item)
    return items


def _from_mirror(client: HttpClient) -> list[dict]:
    data = client.get_json(
        MIRROR_URL,
        params={"lang": "cn", "id": MIRROR_ID},
        headers={"Referer": "https://tophub.today/"},
    )
    rows = data.get("data") or []
    items: list[dict] = []
    for idx, entry in enumerate(rows, start=1):
        word = (entry.get("title") or "").strip()
        if not word:
            continue
        rank = int(entry.get("index") or idx)
        item = make_item(
            "weibo",
            word,
            entry.get("link") or "",
            item_id=f"weibo-mirror:{rank}:{word}",
            hot_value=_parse_hot_value(entry.get("hotValue")),
            rank=rank,
            board="微博热搜(镜像)",
        )
        if item:
            items.append(item)
    return items


def collect(client: HttpClient, cfg: Config) -> list[dict]:
    source = str(cfg.get("collect.platforms.weibo.source", "auto")).lower()
    cookie = cfg.cookie("weibo")

    if cookie and source in ("auto", "official"):
        try:
            items = _from_official(client, cookie)
            if items:
                log.info("微博热搜（官方接口）抓取 %s 条", len(items))
                return items
            log.warning("微博官方接口返回空列表")
        except Exception as exc:
            log.warning("微博官方接口失败: %s", exc)
            if source == "official":
                raise

    if source == "official" and not cookie:
        raise RuntimeError("未配置微博 cookie，无法使用 official 模式")

    # 2) 今日热榜镜像（免登录，稳定）
    try:
        node = str(cfg.get("collect.platforms.weibo.tophub_node", "KqndgxeLl9"))
        rows = tophub.fetch_node(client, node, limit=50)
        if rows:
            items: list[dict] = []
            for row in rows:
                item = make_item(
                    "weibo",
                    row["title"],
                    row["url"],
                    item_id=f"weibo-tophub:{row['rank']}:{row['title']}",
                    hot_value=row["hot_value"],
                    rank=row["rank"],
                    board="微博热搜(今日热榜)",
                    extra={"hot_text": row.get("hot_text", "")},
                )
                if item:
                    items.append(item)
            log.info("微博热搜（今日热榜镜像）抓取 %s 条", len(items))
            return items
    except Exception as exc:
        log.warning("微博热榜镜像失败，尝试备用接口: %s", exc)

    # 3) 备用 JSON 镜像
    items = _from_mirror(client)
    log.info("微博热搜（备用镜像）抓取 %s 条", len(items))
    return items
