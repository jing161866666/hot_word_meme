from __future__ import annotations

import logging
from datetime import datetime, time as dtime
from functools import partial
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Config
from .pipeline import run_daily, run_weekly
from .store import Store

log = logging.getLogger(__name__)

DAY_MAP = {
    "mon": "mon", "tue": "tue", "wed": "wed", "thu": "thu",
    "fri": "fri", "sat": "sat", "sun": "sun",
    "monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu",
    "friday": "fri", "saturday": "sat", "sunday": "sun",
}


def parse_hhmm(value: str) -> dtime:
    hour, minute = str(value).split(":", 1)
    return dtime(int(hour), int(minute))


def _job_daily(cfg: Config) -> None:
    log.info("定时任务触发：每日采集 + 刷新本周候选")
    with Store(cfg.path("paths.db")) as store:
        run_daily(cfg, store)


def _job_weekly(cfg: Config) -> None:
    log.info("定时任务触发：周报生成")
    with Store(cfg.path("paths.db")) as store:
        run_weekly(cfg, store)


def serve(cfg: Config, catch_up: bool = True) -> None:
    tz_name = cfg.get("timezone", "Asia/Shanghai")
    tz = ZoneInfo(tz_name)
    daily_times = [parse_hhmm(t) for t in (cfg.get("schedule.daily_times") or [cfg.get("schedule.daily", "08:00")])]
    earliest = min(daily_times)
    weekly_at = parse_hhmm(cfg.get("schedule.weekly", "08:20"))
    weekly_day = DAY_MAP.get(str(cfg.get("schedule.weekly_day", "mon")).lower(), "mon")

    if catch_up:
        now = datetime.now(tz)
        today = now.date().isoformat()
        with Store(cfg.path("paths.db")) as store:
            last = store.last_run_date("collect")
        if last != today and now.time() >= earliest:
            log.info("检测到今日尚未采集，执行补跑")
            _job_daily(cfg)

    scheduler = BlockingScheduler(timezone=tz)
    for idx, at in enumerate(daily_times):
        scheduler.add_job(
            partial(_job_daily, cfg),
            CronTrigger(hour=at.hour, minute=at.minute, timezone=tz),
            id=f"daily_collect_{idx}",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
            replace_existing=True,
        )
    scheduler.add_job(
        partial(_job_weekly, cfg),
        CronTrigger(day_of_week=weekly_day, hour=weekly_at.hour, minute=weekly_at.minute, timezone=tz),
        id="weekly_report",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=7200,
        replace_existing=True,
    )

    log.info("调度器已启动（%s）：每天 %s 采集并追加候选；每周%s %s 生成上周汇总", tz_name,
             "、".join(at.strftime("%H:%M") for at in daily_times), weekly_day, weekly_at.strftime("%H:%M"))
    now = datetime.now(tz)
    for job in scheduler.get_jobs():
        try:
            next_run = job.trigger.get_next_fire_time(None, now)
        except Exception:
            next_run = None
        log.info("  任务 %s 下次运行：%s", job.id, next_run)
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("调度器已停止")
