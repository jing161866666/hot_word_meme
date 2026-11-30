from __future__ import annotations

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ..analyze import build_daily_terms
from ..config import Config
from ..http import HttpClient
from ..store import Store
from ..text import canonical
from . import COLLECTORS, PLATFORM_NAMES

log = logging.getLogger(__name__)

ORDER = ("baidu", "bilibili", "weibo", "xiaohongshu")


def dedupe_items(items: list[dict]) -> list[dict]:
    """同一平台同一标题只保留热度最高的一条（避免多榜单互相重复）。"""
    best: dict[tuple[str, str], dict] = {}
    for item in items:
        key = (item["platform"], canonical(item["title"]))
        prev = best.get(key)
        if prev is None or (item.get("hot_value") or 0) > (prev.get("hot_value") or 0):
            best[key] = item
    return list(best.values())


def run_collection(
    cfg: Config,
    store: Store,
    platforms: list[str] | None = None,
    run_date: str | None = None,
) -> dict:
    tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    now = datetime.now(tz)
    run_date = run_date or now.date().isoformat()
    run_id = store.start_run("collect", now.isoformat(timespec="seconds"))

    client = HttpClient(
        timeout=int(cfg.get("collect.timeout", 20)),
        retries=int(cfg.get("collect.retries", 3)),
        delay=float(cfg.get("collect.delay", 1.2)),
    )
    max_items = int(cfg.get("collect.max_items_per_platform", 80))
    summary: dict[str, dict] = {}

    selected = [p for p in ORDER if (not platforms or p in platforms)]
    for name in selected:
        if not bool(cfg.get(f"collect.platforms.{name}.enabled", True)):
            log.info("%s 未启用，跳过", PLATFORM_NAMES.get(name, name))
            continue
        collector = COLLECTORS.get(name)
        if not collector:
            continue
        started = time.perf_counter()
        try:
            items = [it for it in (collector(client, cfg) or []) if it]
            items = dedupe_items(items)[:max_items]
            for item in items:
                item["run_date"] = run_date
            if items:
                store.delete_items(run_date, name)
            count = store.upsert_items(items)
            elapsed = time.perf_counter() - started
            store.log_fetch(run_date, name, "ok", count, elapsed, "", now.isoformat(timespec="seconds"))
            summary[name] = {"status": "ok", "count": count, "elapsed": round(elapsed, 2)}
            log.info("%s 采集完成：%s 条，耗时 %.1fs", PLATFORM_NAMES.get(name, name), count, elapsed)
        except Exception as exc:
            elapsed = time.perf_counter() - started
            store.log_fetch(run_date, name, "error", 0, elapsed, str(exc), now.isoformat(timespec="seconds"))
            summary[name] = {"status": "error", "count": 0, "error": str(exc)}
            log.exception("%s 采集失败", PLATFORM_NAMES.get(name, name))
        time.sleep(float(cfg.get("collect.delay", 1.2)))

    term_count = 0
    try:
        rows = build_daily_terms(store, run_date, cfg)
        term_count = len(rows)
    except Exception:
        log.exception("每日词表生成失败")

    ok = any(v.get("status") == "ok" for v in summary.values())
    total = sum(v.get("count", 0) for v in summary.values())
    detail = f"items={total}, terms={term_count}, platforms={list(summary)}"
    store.finish_run(run_id, "ok" if ok else "error", datetime.now(tz).isoformat(timespec="seconds"), detail)
    log.info("采集任务结束：%s", detail)
    return {"run_date": run_date, "summary": summary, "terms": term_count, "total": total}
