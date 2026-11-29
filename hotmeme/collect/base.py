from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any


def _hash_id(*parts: str) -> str:
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:16]


def make_item(
    platform: str,
    title: str,
    url: str = "",
    *,
    item_id: str | None = None,
    author: str = "",
    hot_value: float | None = None,
    rank: int | None = None,
    board: str = "",
    published_at: str = "",
    extra: dict[str, Any] | None = None,
    now: datetime | None = None,
    run_date: str | None = None,
) -> dict[str, Any] | None:
    title = " ".join((title or "").split())
    if not title or len(title) < 2:
        return None
    now = now or datetime.now()
    run_date = run_date or now.date().isoformat()
    if not item_id:
        item_id = _hash_id(platform, url or title, board, author)
    return {
        "platform": platform,
        "item_id": str(item_id),
        "board": board,
        "title": title[:300],
        "url": url or "",
        "author": (author or "")[:100],
        "hot_value": float(hot_value) if hot_value is not None else None,
        "rank": int(rank) if rank is not None else None,
        "published_at": published_at or "",
        "collected_at": now.isoformat(timespec="seconds"),
        "run_date": run_date,
        "extra": json.dumps(extra, ensure_ascii=False) if extra else None,
    }
