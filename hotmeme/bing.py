from __future__ import annotations

import base64
import binascii
import logging
import re
import time
from urllib.parse import parse_qs, quote_plus, urlparse

from bs4 import BeautifulSoup

from .http import HttpClient

log = logging.getLogger(__name__)


def _decode_bing_redirect(url: str) -> str:
    if "bing.com/ck/a" not in url:
        return url
    try:
        qs = parse_qs(urlparse(url).query)
        raw = (qs.get("u") or [""])[0]
        if raw.startswith("a1"):
            raw = raw[2:]
        raw += "=" * (-len(raw) % 4)
        return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore") or url
    except (ValueError, binascii.Error):
        return url


def parse_results(html_text: str) -> list[dict]:
    soup = BeautifulSoup(html_text, "lxml")
    out: list[dict] = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        if not a:
            continue
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        url = _decode_bing_redirect(a.get("href", ""))
        if not title or not url.startswith("http"):
            continue
        snippet = ""
        p = li.find("p")
        if p:
            snippet = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        out.append({"title": title, "url": url, "snippet": snippet})
    return out


def search(client: HttpClient, query: str, pages: int = 1, delay: float = 1.0) -> list[dict]:
    results: list[dict] = []
    for page in range(1, pages + 1):
        first = 1 + (page - 1) * 10
        url = "https://cn.bing.com/search?q=" + quote_plus(query) + f"&count=10&first={first}&setlang=zh-hans&cc=cn"
        try:
            html_text = client.get_text(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                    "Referer": "https://cn.bing.com/",
                },
            )
        except Exception as exc:  # 网络问题不阻断整条流程
            log.warning("必应检索失败 query=%s page=%s: %s", query, page, exc)
            break
        page_results = parse_results(html_text)
        if not page_results:
            break
        results.extend(page_results)
        time.sleep(delay)
    return results
