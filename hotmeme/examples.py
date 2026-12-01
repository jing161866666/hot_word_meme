from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse, urlunparse

from . import bing, so360
from .config import Config
from .http import HttpClient
from .text import canonical, clean_text, truncate

log = logging.getLogger(__name__)

BILI_SEARCH = "https://api.bilibili.com/x/web-interface/search/type"
BILI_SPI = "https://api.bilibili.com/x/frontend/finger/spi"
WEIBO_SEARCH = "https://m.weibo.cn/api/container/getIndex"


def _norm_url(url: str) -> str:
    if not url:
        return ""
    p = urlparse(url)
    return urlunparse((p.scheme, p.netloc, p.path, "", p.query, ""))


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", clean_text(text or "")).strip()


class ExampleCollector:
    """多源检索某条热梗的使用实例：必应 + B站 + 微博（可选）。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = HttpClient(
            timeout=int(cfg.get("collect.timeout", 20)),
            retries=int(cfg.get("collect.retries", 3)),
            delay=float(cfg.get("examples.request_delay", 1.5)),
        )
        self._bili_cookies: dict[str, str] | None = None

    # ---------- 必应 ----------
    def _bing(self, term: str, query: str, pages: int, out: list[dict], seen: set[str]) -> None:
        for row in bing.search(self.client, query, pages=pages, delay=float(self.cfg.get("examples.request_delay", 1.5))):
            text = f"{row['title']} {row['snippet']}"
            if canonical(term) not in canonical(text):
                continue
            url = _norm_url(row["url"])
            if not url or url in seen:
                continue
            if any(domain in url for domain in ("zhidao.baidu.com", "baike.baidu.com", "wenku.baidu.com")):
                continue  # 百科/问答页是解释而不是用例
            seen.add(url)
            out.append(
                {
                    "source": "必应",
                    "title": truncate(row["title"], 120),
                    "snippet": truncate(row["snippet"], 220),
                    "url": row["url"],
                    "author": urlparse(row["url"]).netloc,
                    "published_at": "",
                }
            )

    # ---------- 360 搜索 ----------
    def _so360(self, term: str, query: str, pages: int, out: list[dict], seen: set[str]) -> None:
        for row in so360.search(
            self.client, query, pages=pages, delay=float(self.cfg.get("examples.request_delay", 1.5))
        ):
            text = f"{row['title']} {row['snippet']}"
            if canonical(term) not in canonical(text):
                continue
            url = _norm_url(row["url"])
            if not url or url in seen:
                continue
            if "image.so.com" in url or "ai.so.com" in url:
                continue
            seen.add(url)
            out.append(
                {
                    "source": "360搜索",
                    "title": truncate(row["title"], 120),
                    "snippet": truncate(row["snippet"], 220),
                    "url": row["url"],
                    "author": "so.com",
                    "published_at": "",
                }
            )

    # ---------- B站 ----------
    def _bili_cookie(self) -> dict[str, str]:
        if self._bili_cookies is not None:
            return self._bili_cookies
        cookies: dict[str, str] = {}
        try:
            data = self.client.get_json(
                BILI_SPI, headers={"Referer": "https://www.bilibili.com/"}
            ).get("data") or {}
            if data.get("b_3"):
                cookies["buvid3"] = data["b_3"]
            if data.get("b_4"):
                cookies["buvid4"] = data["b_4"]
        except Exception as exc:
            log.warning("获取 B 站 buvid 失败: %s", exc)
        self._bili_cookies = cookies
        return cookies

    def _bilibili(self, term: str, pages: int, out: list[dict], seen: set[str]) -> None:
        for page in range(1, pages + 1):
            try:
                data = self.client.get_json(
                    BILI_SEARCH,
                    params={"search_type": "video", "keyword": term, "page": str(page)},
                    headers={"Referer": "https://search.bilibili.com/"},
                    cookies=self._bili_cookie(),
                )
            except Exception as exc:
                log.warning("B站用例检索失败 term=%s: %s", term, exc)
                return
            if data.get("code") != 0:
                log.warning("B站检索返回 code=%s term=%s", data.get("code"), term)
                return
            for row in (data.get("data") or {}).get("result") or []:
                title = _strip_tags(row.get("title") or "")
                desc = _strip_tags(row.get("description") or "")
                tag = _strip_tags(row.get("tag") or "")
                if canonical(term) not in canonical(f"{title} {desc} {tag}"):
                    continue
                bvid = row.get("bvid") or ""
                url = f"https://www.bilibili.com/video/{bvid}" if bvid else ""
                url = _norm_url(url)
                if not url or url in seen:
                    continue
                seen.add(url)
                pub = row.get("pubdate")
                published = ""
                if isinstance(pub, (int, float)) and pub > 0:
                    published = datetime.fromtimestamp(pub).strftime("%Y-%m-%d %H:%M")
                out.append(
                    {
                        "source": "B站",
                        "title": truncate(title, 120),
                        "snippet": truncate(desc or (f"标签：{tag}" if tag else ""), 220),
                        "url": url,
                        "author": _strip_tags(row.get("author") or ""),
                        "published_at": published,
                    }
                )
            time.sleep(float(self.cfg.get("examples.request_delay", 1.5)))

    # ---------- 微博 ----------
    def _weibo(self, term: str, out: list[dict], seen: set[str]) -> None:
        cookie = self.cfg.cookie("weibo")
        if not cookie or not bool(self.cfg.get("examples.enable_weibo", True)):
            return
        from .http import parse_cookie_header

        container = f"100103type=1&q={term}"
        try:
            data = self.client.get_json(
                WEIBO_SEARCH,
                params={"containerid": container, "page_type": "searchall"},
                headers={
                    "Referer": "https://m.weibo.cn/",
                    "MWeibo-Pwa": "1",
                    "X-Requested-With": "XMLHttpRequest",
                },
                cookies=parse_cookie_header(cookie),
            )
        except Exception as exc:
            log.warning("微博用例检索失败 term=%s: %s", term, exc)
            return
        if data.get("ok") != 1:
            log.warning("微博检索未登录或受限 term=%s ok=%s", term, data.get("ok"))
            return
        for card in (data.get("data") or {}).get("cards") or []:
            if card.get("card_type") != 9:
                continue
            mblog = card.get("mblog") or {}
            text = _strip_tags(mblog.get("text") or "")
            if canonical(term) not in canonical(text):
                continue
            mid = mblog.get("id") or ""
            url = f"https://m.weibo.cn/detail/{mid}" if mid else ""
            url = _norm_url(url)
            if not url or url in seen:
                continue
            seen.add(url)
            out.append(
                {
                    "source": "微博",
                    "title": truncate(text, 120),
                    "snippet": truncate(text, 220),
                    "url": url,
                    "author": _strip_tags((mblog.get("user") or {}).get("screen_name") or ""),
                    "published_at": mblog.get("created_at") or "",
                }
            )

    # ---------- 对外入口 ----------
    def collect(self, term: str, min_n: int | None = None, max_n: int | None = None) -> list[dict[str, Any]]:
        min_n = int(min_n if min_n is not None else self.cfg.get("examples.per_meme_min", 10))
        max_n = int(max_n if max_n is not None else self.cfg.get("examples.per_meme_max", 20))
        bing_pages = int(self.cfg.get("examples.bing_pages", 2))
        bili_pages = int(self.cfg.get("examples.bilibili_pages", 1))

        out: list[dict] = []
        seen: set[str] = set()

        # 先取平台内真实使用场景（B站/微博），再用搜索引擎补量
        self._bilibili(term, bili_pages, out, seen)
        if len(out) < max_n:
            self._weibo(term, out, seen)
        if len(out) < max_n:
            self._bing(term, f'"{term}"', bing_pages, out, seen)

        if len(out) < min_n:
            variants = [f'"{term}" 梗', f'"{term}" 例句', f'"{term}" 网友', f"{term} 什么意思"]
            for query in variants:
                if len(out) >= max_n:
                    break
                self._bing(term, query, 1, out, seen)

        if len(out) < min_n:
            for query in [f'"{term}"', f'"{term}" 梗', f"{term} 例句"]:
                if len(out) >= max_n:
                    break
                self._so360(term, query, 1, out, seen)

        order = {"B站": 0, "微博": 1, "必应": 2, "360搜索": 3}
        out.sort(key=lambda item: order.get(item["source"], 9))
        out = out[:max_n]
        if len(out) < min_n:
            log.warning("热梗「%s」仅检索到 %s 条用例（目标 %s-%s）", term, len(out), min_n, max_n)
        return out
