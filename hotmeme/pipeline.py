from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .analyze import build_candidates, parse_week, shift_week, week_bounds, week_label
from .collect.service import run_collection
from .config import Config
from .examples import ExampleCollector
from .llm import review_candidates
from .report import build_report
from .store import Store

log = logging.getLogger(__name__)


def resolve_week(cfg: Config, week: str | None, this_week: bool) -> str:
    if week:
        parse_week(week)  # 校验格式
        return week
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date()
    return week_label(today) if this_week else shift_week(week_label(today), -1)


def run_daily_report(cfg: Config, store: Store, run_date: str | None = None, mode: str = "daily") -> dict:
    """采集后刷新“本周”表格里的候选热词，不重新检索用例。"""
    tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    day = date.fromisoformat(run_date) if run_date else datetime.now(tz).date()
    week = week_label(day)
    rows = build_candidates(store, week, cfg)
    raw_count = len(rows)
    if cfg.get("llm.enabled"):
        rows = review_candidates(cfg, rows)
        if raw_count and not rows:
            log.warning("LLM 复核后没有保留任何候选词，本周候选表将为空")
    if rows:
        store.replace_candidates(week, rows)
        store.delete_examples_except(week, [r["term"] for r in rows])
        for cand in store.get_candidates(week):
            existing = len(store.get_examples(week, cand["term"]))
            if existing:
                store.set_example_count(week, cand["term"], existing)
    elif raw_count:
        # LLM 复核后全部不通过：清空本周候选，避免展示旧数据
        store.replace_candidates(week, [])
        store.delete_examples_except(week, [])
    path = build_report(store, week, cfg, mode=mode)
    log.info("本周候选已刷新：%s（%s 个候选）-> %s", week, len(store.get_candidates(week)), path)
    return {"week": week, "path": str(path), "candidates": len(store.get_candidates(week))}


def run_daily(cfg: Config, store: Store, platforms: list[str] | None = None, run_date: str | None = None) -> dict:
    result = run_collection(cfg, store, platforms=platforms, run_date=run_date)
    result["report"] = run_daily_report(cfg, store, run_date=result["run_date"])
    return result


def run_weekly(
    cfg: Config,
    store: Store,
    *,
    week: str | None = None,
    this_week: bool = False,
    with_examples: bool = True,
    top: int | None = None,
    min_examples: int | None = None,
    max_examples: int | None = None,
) -> dict:
    label = resolve_week(cfg, week, this_week)
    start_d, end_d = parse_week(label)
    log.info("开始生成周报：%s（%s ~ %s）", label, start_d, end_d)

    rows = build_candidates(store, label, cfg)
    if not rows and week is None:
        fallback = week_label(
            datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date()
        )
        if fallback != label:
            log.warning("%s 没有数据，回退到本周 %s", label, fallback)
            label = fallback
            rows = build_candidates(store, label, cfg)

    if not rows:
        raise RuntimeError(
            f"{label} 没有可汇总的数据。请先运行 `python -m hotmeme daily` 采集，"
            "或用 `--this-week` 汇总本周已采集的数据。"
        )

    raw_count = len(rows)
    if cfg.get("llm.enabled"):
        rows = review_candidates(cfg, rows)
        if raw_count and not rows:
            log.warning("LLM 复核后没有保留任何候选词，本周将生成空候选表")

    start_d, end_d = parse_week(label)
    item_count = store.item_count_between(start_d.isoformat(), end_d.isoformat())

    if top:
        rows = rows[: int(top)]
    store.replace_candidates(label, rows)
    store.delete_examples_except(label, [r["term"] for r in rows])
    for cand in store.get_candidates(label):
        existing = len(store.get_examples(label, cand["term"]))
        if existing:
            store.set_example_count(label, cand["term"], existing)
    log.info("候选热梗 %s 个：%s", len(rows), "、".join(r["term"] for r in rows[:10]))

    if min_examples is not None:
        cfg.set("examples.per_meme_min", int(min_examples))
    if max_examples is not None:
        cfg.set("examples.per_meme_max", int(max_examples))

    total_examples = 0
    if with_examples:
        collector = ExampleCollector(cfg)
        candidates = store.get_candidates(label)
        for idx, cand in enumerate(candidates, start=1):
            term = cand["term"]
            log.info("[%s/%s] 检索热梗用例：%s", idx, len(candidates), term)
            items = collector.collect(term)
            now_iso = datetime.now().isoformat(timespec="seconds")
            rows_ex = [
                {
                    "week": label,
                    "term": term,
                    "source": e["source"],
                    "title": e["title"],
                    "snippet": e["snippet"],
                    "url": e["url"],
                    "author": e["author"],
                    "published_at": e["published_at"],
                    "fetched_at": now_iso,
                }
                for e in items
            ]
            store.replace_examples(label, term, rows_ex)
            store.set_example_count(label, term, len(rows_ex))
            total_examples += len(rows_ex)
            log.info("  -> %s 条", len(rows_ex))

    path = build_report(store, label, cfg)
    count_examples = len(store.get_examples(label))
    log.info("周报已生成：%s（用例 %s 条）", path, count_examples)
    return {
        "week": label,
        "path": str(path),
        "candidates": len(store.get_candidates(label)),
        "examples": count_examples,
        "total_examples_run": total_examples,
        "items": item_count,
    }


def current_week_label(cfg: Config) -> str:
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date()
    return week_label(today)


def current_week_range(cfg: Config) -> tuple[str, str]:
    start, end = week_bounds(datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date())
    return start.isoformat(), end.isoformat()
