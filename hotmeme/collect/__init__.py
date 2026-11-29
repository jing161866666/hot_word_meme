from __future__ import annotations

from . import baidu, bilibili, weibo, xiaohongshu

COLLECTORS = {
    "baidu": baidu.collect,
    "bilibili": bilibili.collect,
    "weibo": weibo.collect,
    "xiaohongshu": xiaohongshu.collect,
}

PLATFORM_NAMES = {
    "baidu": "百度",
    "bilibili": "B站",
    "weibo": "微博",
    "xiaohongshu": "小红书",
}

__all__ = ["COLLECTORS", "PLATFORM_NAMES"]
