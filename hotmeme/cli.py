from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Sequence

from . import __version__
from .collect import PLATFORM_NAMES
from .collect.service import run_collection
from .config import load
from .logging_setup import setup_logging
from .pipeline import run_daily, run_review, run_weekly
from .store import Store

log = logging.getLogger("hotmeme.cli")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hotmeme",
        description="热梗雷达：每日采集全网新词，每周汇总候选热梗并检索用例。",
    )
    parser.add_argument("--config", default=None, help="配置文件路径（默认 ./config.yaml）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--version", action="version", version=f"hotmeme {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_collect = sub.add_parser("collect", help="采集一次（可指定平台）")
    p_collect.add_argument("--platforms", default="", help="逗号分隔：baidu,bilibili,weibo,xiaohongshu")
    p_collect.add_argument("--date", default=None, help="覆盖采集日期 YYYY-MM-DD（默认今天）")

    p_daily = sub.add_parser("daily", help="每日任务：全平台采集 + 生成当日词表")
    p_daily.add_argument("--date", default=None, help="覆盖采集日期 YYYY-MM-DD（默认今天）")

    p_weekly = sub.add_parser("weekly", help="生成周报：候选热梗 + 用例检索 + Excel")
    p_weekly.add_argument("--week", default=None, help="ISO 周，如 2026-W48（默认上一周）")
    p_weekly.add_argument("--this-week", action="store_true", help="汇总本周（周一到今天）")
    p_weekly.add_argument("--no-examples", action="store_true", help="跳过用例检索，只出候选表")
    p_weekly.add_argument("--top", type=int, default=None, help="只处理得分最高的 N 条热梗")
    p_weekly.add_argument("--min-examples", type=int, default=None, help="每条热梗最少用例数")
    p_weekly.add_argument("--max-examples", type=int, default=None, help="每条热梗最多用例数")

    p_serve = sub.add_parser("serve", help="常驻调度：每天 08:00 采集，每周一生成周报")
    p_serve.add_argument("--no-catch-up", action="store_true", help="启动时不补跑当天遗漏的采集")

    p_review = sub.add_parser("review", help="用 LLM 重跑某天，输出审核副本（不覆盖正式周报）")
    p_review.add_argument("--date", default=None, help="日期 YYYY-MM-DD（默认今天）")
    p_review.add_argument("--out", default=None, help="审核文件输出路径")

    sub.add_parser("status", help="查看数据库与最近运行状态")
    return parser


def _cmd_collect(cfg, store, args, daily: bool = False) -> int:
    raw_platforms = getattr(args, "platforms", "") or ""
    platforms = [p.strip() for p in raw_platforms.split(",") if p.strip()] or None
    if platforms:
        unknown = [p for p in platforms if p not in PLATFORM_NAMES]
        if unknown:
            log.error("未知平台：%s（可选：%s）", ",".join(unknown), ",".join(PLATFORM_NAMES))
            return 2
    if daily:
        result = run_daily(cfg, store, platforms=platforms, run_date=args.date)
    else:
        result = run_collection(cfg, store, platforms=platforms, run_date=args.date)
    print(f"\n采集完成：{result['run_date']}，共 {result['total']} 条，词条 {result['terms']} 个")
    for name, info in result["summary"].items():
        if info["status"] == "ok":
            print(f"  {PLATFORM_NAMES.get(name, name):<4} 成功  {info['count']:>4} 条  {info['elapsed']:.1f}s")
        else:
            print(f"  {PLATFORM_NAMES.get(name, name):<4} 失败  {info.get('error', '')[:80]}")
    if "report" in result:
        print(f"  本周候选已刷新：{result['report']['path']}")
    return 0 if result["total"] > 0 else 1


def _cmd_weekly(cfg, store, args) -> int:
    result = run_weekly(
        cfg,
        store,
        week=args.week,
        this_week=args.this_week,
        with_examples=not args.no_examples,
        top=args.top,
        min_examples=args.min_examples,
        max_examples=args.max_examples,
    )
    print(f"\n周报已生成：{result['path']}")
    print(f"  周期：{result['week']}  候选热梗 {result['candidates']} 个  用例 {result['examples']} 条  内容 {result['items']} 条")
    return 0


def _cmd_review(cfg, store, args) -> int:
    result = run_review(cfg, store, run_date=args.date, out_path=args.out)
    print(f"\n审核副本：{result['path']}")
    print(f"  周期 {result['week']} | LLM 词条 {result['llm_terms']} 个 | 候选 {result['candidates']} 个\n")
    for idx, row in enumerate(result["rows"][:30], start=1):
        try:
            titles = json.loads(row.get("sample_titles") or "[]")
            platforms = json.loads(row.get("platforms") or "[]")
        except (ValueError, TypeError):
            titles, platforms = [], []
        sample = titles[0][:42] if titles else ""
        print(
            f"{idx:>2}. {row['term']:<12} 得分 {row['score']:.3f} | "
            f"词频 {row['freq']} | 内容 {row['doc_freq']} | {'/'.join(platforms)} | {sample}"
        )
    return 0


def _cmd_status(cfg, store, args) -> int:
    summary = store.summary()
    print(f"配置文件：{cfg.source}")
    print(f"数据库：  {cfg.path('paths.db')}")
    print(f"数据量：  内容 {summary['items']} 条 | 词条 {summary['terms']} 行 | 候选 {summary['candidates']} 个 | 用例 {summary['examples']} 条")
    weeks = store.weeks()
    if weeks:
        print(f"已有周报周期：{', '.join(weeks[:8])}")
    print("\n最近运行：")
    for row in store.recent_runs(8):
        print(f"  #{row['id']:<3} {row['kind']:<8} {row['started_at'][:19]}  {row['status']:<8} {row['detail'] or ''}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # pythonw.exe 没有控制台，stdout/stderr 为 None；重定向到空设备，日志仍写文件
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load(args.config)
    setup_logging(cfg.path("paths.log_dir"), args.verbose)
    log.info("hotmeme %s | 配置：%s", __version__, cfg.source)

    store = Store(cfg.path("paths.db"))
    try:
        if args.command == "collect":
            return _cmd_collect(cfg, store, args)
        if args.command == "daily":
            return _cmd_collect(cfg, store, args, daily=True)
        if args.command == "weekly":
            return _cmd_weekly(cfg, store, args)
        if args.command == "review":
            return _cmd_review(cfg, store, args)
        if args.command == "status":
            return _cmd_status(cfg, store, args)
        if args.command == "serve":
            from .scheduler import serve

            store.close()
            serve(cfg, catch_up=not args.no_catch_up)
            return 0
        parser.print_help()
        return 2
    except (RuntimeError, ValueError) as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        log.info("已中断")
        return 130
    finally:
        try:
            store.close()
        except Exception:
            pass
