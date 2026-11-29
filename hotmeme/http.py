from __future__ import annotations

import logging
import random
import time
from typing import Any

import requests

log = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]


class HttpError(RuntimeError):
    pass


class RetryableError(RuntimeError):
    pass


def parse_cookie_header(raw: str) -> dict[str, str]:
    """把浏览器复制出来的 `a=1; b=2` cookie 字符串转成字典。"""
    out: dict[str, str] = {}
    for chunk in (raw or "").split(";"):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        out[k.strip()] = v.strip()
    return out


class HttpClient:
    def __init__(self, timeout: int = 20, retries: int = 3, delay: float = 1.2):
        self.timeout = timeout
        self.retries = retries
        self.delay = delay
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
                "Connection": "keep-alive",
            }
        )

    def _headers(self, extra: dict[str, str] | None) -> dict[str, str]:
        headers = {"User-Agent": random.choice(USER_AGENTS)}
        if extra:
            headers.update(extra)
        return headers

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        timeout: int | None = None,
        allow_status: tuple[int, ...] = (),
    ) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(
                    url,
                    params=params,
                    headers=self._headers(headers),
                    cookies=cookies or None,
                    timeout=timeout or self.timeout,
                )
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    raise RetryableError(f"HTTP {resp.status_code}")
                if resp.status_code >= 400 and resp.status_code not in allow_status:
                    raise HttpError(f"HTTP {resp.status_code} for {url}")
                return resp
            except (requests.RequestException, RetryableError) as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
                backoff = min(20.0, 1.5 * (2**attempt)) + random.uniform(0, 0.8)
                log.warning("请求失败(%s/%s) %s: %s，%.1fs 后重试", attempt + 1, self.retries, url, exc, backoff)
                time.sleep(backoff)
        raise HttpError(f"请求最终失败 {url}: {last_error}")

    @staticmethod
    def decode(resp: requests.Response) -> str:
        raw = resp.content
        for enc in ("utf-8", "gb18030"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "ignore")

    def get_text(self, url: str, **kwargs: Any) -> str:
        return self.decode(self.get(url, **kwargs))

    def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.get(url, **kwargs)
        try:
            return resp.json()
        except ValueError as exc:
            raise HttpError(f"返回不是合法 JSON: {url} ({exc})") from exc

    def sleep(self) -> None:
        time.sleep(self.delay + random.uniform(0, 0.5))
