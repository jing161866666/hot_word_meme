from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "timezone": "Asia/Shanghai",
    "schedule": {
        "daily": "08:00",
        "daily_times": ["08:00", "13:00", "19:00"],
        "weekly_day": "mon",
        "weekly": "08:20",
    },
    "collect": {
        "timeout": 20,
        "retries": 3,
        "delay": 1.2,
        "max_items_per_platform": 80,
        "platforms": {
            "baidu": {"enabled": True},
            "bilibili": {"enabled": True, "popular_pages": 3, "include_ranking": True},
            "weibo": {"enabled": True, "source": "auto", "tophub_node": "KqndgxeLl9"},
            "xiaohongshu": {
                "enabled": True,
                "mode": "tophub",
                "tophub_node": "L4MdA5ldxD",
                "seed_keywords": [],
                "queries": [],
            },
        },
    },
    "cookies": {"weibo": "", "xiaohongshu": ""},
    "hanlp": {
        "enabled": True,
        "base_url": "https://www.hanlp.com/hanlp/v21/redirect",
        "auth": "",
        "auth_env": "HANLP_AUTH",
        "timeout": 60,
        "batch_size": 50,
    },
    "llm": {
        "enabled": True,
        "mode": "segment",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen4-max",
        "api_key": "",
        "api_key_env": "DASHSCOPE_API_KEY",
        "timeout": 90,
        "batch_size": 12,
        "segment_batch_size": 10,
        "min_confidence": 0.6,
        "max_candidates": 80,
        "on_error": "keep",
    },
    "analysis": {
        "top_candidates": 12,
        "daily_top_candidates": 20,
        "min_freq": 1,
        "min_doc_freq": 1,
        "min_platforms": 1,
        "baseline_weeks": 4,
        "max_term_len": 12,
        "extra_stopwords": [],
        "weights": {
            "freq": 0.28,
            "platform": 0.18,
            "novelty": 0.25,
            "burst": 0.08,
            "meme": 0.13,
            "oov": 0.08,
        },
    },
    "examples": {
        "per_meme_min": 10,
        "per_meme_max": 20,
        "daily_min": 5,
        "daily_max": 5,
        "bing_pages": 2,
        "bilibili_pages": 2,
        "enable_weibo": True,
        "request_delay": 1.5,
    },
    "paths": {"db": "data/hotmeme.db", "export_dir": "exports", "log_dir": "logs"},
    "report": {
        "title": "全网新词与热梗周报",
        "top_titles_in_summary": 3,
        "keep_snapshots": True,
        "snapshot_dir": "exports/snapshots",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """配置对象：点号取值，路径相对配置文件所在目录解析。"""

    def __init__(self, data: dict[str, Any], root: Path, source: Path | None = None):
        self.data = data
        self.root = Path(root).resolve()
        self.source = source

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        cur = self.data
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value

    def path(self, dotted: str, default: str | None = None) -> Path:
        raw = self.get(dotted, default)
        if raw is None:
            raise KeyError(dotted)
        p = Path(str(raw)).expanduser()
        return p if p.is_absolute() else (self.root / p)

    def ensure_dirs(self) -> None:
        self.path("paths.db").parent.mkdir(parents=True, exist_ok=True)
        self.path("paths.export_dir").mkdir(parents=True, exist_ok=True)
        self.path("paths.log_dir").mkdir(parents=True, exist_ok=True)

    def cookie(self, platform: str) -> str:
        env_key = f"HOTMEME_{platform.upper()}_COOKIE"
        return (os.environ.get(env_key) or self.get(f"cookies.{platform}", "") or "").strip()


def default_config_path() -> Path:
    env = os.environ.get("HOTMEME_CONFIG")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "config.yaml"


def _load_dotenv(root: Path) -> None:
    """读取项目根目录的 .env（已被 gitignore），不覆盖已有环境变量。"""
    env_file = root / ".env"
    if not env_file.exists():
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else default_config_path()
    cfg_path = cfg_path.resolve()
    _load_dotenv(cfg_path.parent)
    user: dict[str, Any] = {}
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as fh:
            user = yaml.safe_load(fh) or {}
    data = _deep_merge(DEFAULTS, user)
    cfg = Config(data, cfg_path.parent, cfg_path)
    cfg.ensure_dirs()
    return cfg
