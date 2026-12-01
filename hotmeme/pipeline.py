from __future__ import annotations

import logging
import shutil
import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .analyze import build_candidates, build_daily_terms, parse_week, shift_week, week_bounds, week_label
from .collect.service import run_collection
from .config import Config
from .examples import ExampleCollector
from .hanlp import annotate_sentiment, extract_hanlp_terms_for_date
from .llm import extract_terms_for_date, review_candidates
from .report import build_report
from .store import Store

log = logging.getLogger(__name__)


def resolve_week(cfg: Config, week: str | None, this_week: bool) -> str:
    if week:
        parse_week(week)  # 校验格式
        return week
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))).date()
    return week_label(today) if this_week else shift_week(week_label(today), -1)


def run_daily_report(
    cfg: Config,
    store: Store,
    run_date: str | None = None,
    mode: str = "daily",
    with_examples: bool = False,
    out_path: str | None = None,
) -> dict:
    """采集后刷新“本周”候选；with_examples=True 时给每个词补 5 条用例和情感极性。"""
    tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    day = date.fromisoformat(run_date) if run_date else datetime.now(tz).date()
    week = week_label(day)
    daily_top = int(cfg.get("analysis.daily_top_candidates", 20))
    cfg.set("analysis.top_candidates", max(60, daily_top * 3))
    cfg.set("llm.max_candidates", max(40, daily_top * 2))
    rows = build_candidates(store, week, cfg, day=day.isoformat())
    raw_count = len(rows)
    if cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "review":
        reviewed = review_candidates(cfg, rows[:40])
        kept_terms = {r["term"] for r in reviewed}
        # 复核不足 20 条时，只从未送审的尾部候选补足，避免把“本意旧词”又补回来
        tail = [r for r in rows[40:] if r["term"] not in kept_terms]
        need = max(0, daily_top - len(reviewed))
        for cand in tail[:need]:
            cand["is_fallback"] = 1
        rows = reviewed + tail[:need]
        if raw_count and not rows:
            log.warning("DeepSeek 复核后没有保留任何候选词")
    if len(rows) > daily_top:
        rows = rows[:daily_top]
    # 按天写入历史快照，不覆盖前一天
    snapshot_at = datetime.now(tz).isoformat(timespec="microseconds")
    for row in rows:
        row["snapshot_at"] = snapshot_at
        row["run_date"] = day.isoformat()
    store.append_candidate_runs(rows)

    if with_examples:
        collector = ExampleCollector(cfg)
        min_n = int(cfg.get("examples.daily_min", 5))
        max_n = int(cfg.get("examples.daily_max", 5))
        for cand in rows:
            term = cand["term"]
            items = collector.collect(term, min_n=min_n, max_n=max_n)
            items = annotate_sentiment(cfg, items)
            now_iso = datetime.now().isoformat(timespec="seconds")
            example_rows = [
                {
                    "week": week,
                    "term": term,
                    "source": e["source"],
                    "title": e["title"],
                    "snippet": e["snippet"],
                    "url": e["url"],
                    "author": e["author"],
                    "published_at": e["published_at"],
                    "sentiment": e.get("sentiment"),
                    "fetched_at": now_iso,
                }
                for e in items
            ]
            store.replace_examples(week, term, example_rows)
            store.set_candidate_run_example_count(snapshot_at, term, len(example_rows))
            log.info("  每日用例 %s -> %s 条", term, len(example_rows))

    start_d, end_d = week_bounds(day)
    all_rows = store.candidate_runs_between(start_d.isoformat(), end_d.isoformat()) or rows
    path = build_report(store, week, cfg, mode=mode, run_date=day.isoformat(),
                        candidates_override=all_rows, output_path=out_path)
    log.info("每日候选取样已追加：%s %s（本次 %s 条，累计 %s 条）-> %s",
             day, snapshot_at, len(rows), len(all_rows), path)
    return {"week": week, "path": str(path), "candidates": len(all_rows), "snapshot_at": snapshot_at}


def run_daily(cfg: Config, store: Store, platforms: list[str] | None = None, run_date: str | None = None) -> dict:
    result = run_collection(cfg, store, platforms=platforms, run_date=run_date)
    if cfg.get("hanlp.enabled"):
        count = extract_hanlp_terms_for_date(cfg, store, result["run_date"])
    elif cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "segment":
        count = extract_terms_for_date(cfg, store, result["run_date"])
    else:
        count = 0
    if count:
        build_daily_terms(store, result["run_date"], cfg)
    result["report"] = run_daily_report(cfg, store, run_date=result["run_date"], with_examples=True)
    return result


def run_review(cfg: Config, store: Store, run_date: str | None = None, out_path: str | None = None) -> dict:
    """用 LLM 重跑某天的分词与候选，输出审核副本，不覆盖正式周报、不改主库。"""
    tz = ZoneInfo(cfg.get("timezone", "Asia/Shanghai"))
    day = date.fromisoformat(run_date) if run_date else datetime.now(tz).date()
    week = week_label(day)

    tmp_dir = Path(tempfile.mkdtemp(prefix="hotmeme-review-"))
    tmp_db = tmp_dir / "review.db"
    try:
        dst = sqlite3.connect(tmp_db)
        store.conn.backup(dst)
        dst.close()

        with Store(tmp_db) as tmp_store:
            cfg.set("analysis.top_candidates", max(40, int(cfg.get("analysis.top_candidates", 12))))
            cfg.set("llm.max_candidates", max(80, int(cfg.get("llm.max_candidates", 80))))
            term_count = 0
            if cfg.get("hanlp.enabled"):
                term_count = extract_hanlp_terms_for_date(cfg, tmp_store, day.isoformat())
            elif cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "segment":
                term_count = extract_terms_for_date(cfg, tmp_store, day.isoformat())
            rows = build_candidates(tmp_store, week, cfg)
            if cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "review":
                rows = review_candidates(cfg, rows)
            tmp_store.replace_candidates(week, rows)

            if out_path:
                target = Path(out_path)
            else:
                stamp = datetime.now().strftime("%Y%m%d_%H%M")
                target = cfg.path("paths.export_dir") / f"审核_热梗_{week}_{stamp}.xlsx"

            path = build_report(tmp_store, week, cfg, mode="review", output_path=target)
        log.info("审核副本已生成：%s（LLM 词条 %s，候选 %s）", path, term_count, len(rows))
        return {
            "week": week,
            "path": str(path),
            "llm_terms": term_count,
            "candidates": len(rows),
            "rows": rows,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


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
    if cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "review":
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
            items = annotate_sentiment(cfg, items)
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
                    "sentiment": e.get("sentiment"),
                    "fetched_at": now_iso,
                }
                for e in items
            ]
            store.replace_examples(label, term, rows_ex)
            store.set_example_count(label, term, len(rows_ex))
            total_examples += len(rows_ex)
            log.info("  -> %s 条", len(rows_ex))

    # 周度汇总也作为一块追加到候选历史，不覆盖每日快照
    week_end = end_d - timedelta(days=1)
    weekly_snapshot = week_end.isoformat() + "T23:59:59"
    for row in rows:
        row["snapshot_at"] = weekly_snapshot
        row["run_date"] = week_end.isoformat()
    store.append_candidate_runs(rows)

    history = store.candidate_runs_between(start_d.isoformat(), end_d.isoformat())
    path = build_report(store, label, cfg, candidates_override=history or rows)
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
