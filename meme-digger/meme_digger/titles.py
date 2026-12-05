"""从视频标题里解析“梗名”。

梗指南 / 梗百科 的标题高度模板化，例如：
    派大星跳伞是什么梗【梗指南】
    小镇做题家是什么梗【梗指南】
    2 0 2 5 热 梗 年 度 总 结【梗指南】
    【梗百科218】东百往事
所以可以用规则低成本地拿到「术语候选」，再交给 LLM 补释义。
"""
from __future__ import annotations

import re

# 需要整条视频忽略的“非单梗”内容
ROUNDUP_PAT = re.compile(
    r"(年度总结|年度盘点|十大|盘点|合集|大赏|预告|直播回放|Q\s*&\s*A|问答|"
    r"一周|月度|本周|上新|开箱|杂谈|公告)"
)
BRACKET_PAT = re.compile(r"[【\[（(][^】\]）)]*[】\]）)]")
# 梗名一般就截止在「是啥梗 / 是什么梗」这里，后面的都是副标题
HEAD_PAT = re.compile(r"(是什么梗|是啥梗|是什么意思|什么意思|什么梗|啥梗|是什么|是啥)")
TAIL_PAT = re.compile(
    r"(是什么梗|是啥梗|什么梗|是甚么梗|啥梗|什么意思|是什么|的梗|梗)$"
)
NOISE_PAT = re.compile(r"[\s\u3000·・\.。,，!！?？~～\-—_/\\|:：;；\"'“”‘’]+")
SPLIT_PAT = re.compile(r"[、,，/]|(?:\s+和\s+)|(?:\s+与\s+)")


def clean_title(title: str) -> str:
    """去掉【梗指南】这类水印、多余空格和标点。"""
    t = BRACKET_PAT.sub("", title or "")
    # 被空格拆散的字幕体： "2 0 2 5 热 梗" -> "2025热梗"
    if re.search(r"(?:\S\s){2,}\S", t):
        squeezed = re.sub(r"\s+", "", t)
        if len(squeezed) >= 2:
            t = squeezed
    t = NOISE_PAT.sub("", t)
    return t.strip()


def strip_tail(term: str) -> str:
    prev = None
    while prev != term:
        prev = term
        term = TAIL_PAT.sub("", term).strip()
    return term


def extract_terms(title: str) -> list[str]:
    """返回该标题对应的梗名候选（通常是 1 个，偶发并列 2 个）。"""
    t = clean_title(title)
    if not t or ROUNDUP_PAT.search(t):
        return []
    m = HEAD_PAT.search(t)
    if m and m.start() > 0:
        t = t[: m.start()]
    core = strip_tail(t)
    if not core or core in {"梗", "热梗", "网络热梗"}:
        return []
    if len(core) > 20:
        # 去掉「是啥梗」后还是长句子，多半整条标题就是一句话，不当术语
        return []
    # "A、B" 并列：拆开，但过长的多半是整句，不拆
    parts = [p for p in SPLIT_PAT.split(core) if p]
    if 1 < len(parts) <= 3 and all(1 < len(p) <= 12 for p in parts):
        return [p for p in dict.fromkeys(parts)]
    return [core]


def normalize_term(term: str) -> str:
    """用于跨视频去重的归一化键。"""
    t = clean_title(term)
    t = strip_tail(t)
    t = t.replace(" ", "").lower()
    return t


def is_roundup(title: str) -> bool:
    return bool(ROUNDUP_PAT.search(clean_title(title)))
