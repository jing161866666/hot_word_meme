"""把抓取到的视频聚类成「热词」，并结构化出释义 / 语境 / 年龄 / 流行时间。

两条路径：
* LLMExtractor  —— 走 OpenAI 兼容接口（DeepSeek / Moonshot / 通义 / OpenAI 均可），质量最好
* RuleExtractor —— 无 API Key 时的兜底，只产出可确定性计算的字段
"""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

import requests

from .bili import VideoMeta
from .titles import extract_terms, normalize_term

UNKNOWN = "未知"


@dataclass
class MemeRecord:
    term: str = ""
    definition: str = ""
    context: str = ""
    quotes: str = ""
    age_group: str = ""
    popularity: str = ""
    origin: str = ""
    platform: str = ""
    confidence: str = ""
    notes: str = ""
    # 由数据计算，不由模型编
    video_count: int = 0
    first_date: str = ""
    last_date: str = ""
    top_bvid: str = ""
    top_title: str = ""
    top_views: int = 0
    sources: list[str] = field(default_factory=list)
    accounts: list[str] = field(default_factory=list)

    def to_row(self) -> list[Any]:
        return [
            self.term,
            self.definition,
            self.context,
            self.quotes,
            self.age_group,
            self.popularity,
            self.origin,
            self.platform,
            self.confidence,
            self.video_count,
            self.first_date,
            self.last_date,
            self.top_bvid,
            self.top_title,
            self.top_views,
            " / ".join(self.accounts),
            " ".join(self.sources[:3]),
            self.notes,
        ]


HEADERS = [
    "热词", "释义", "上下文", "语境原句", "主要受众年龄", "流行时间",
    "出处/来源", "主要平台", "可信度", "收录视频数", "最早收录", "最近收录",
    "代表视频BV", "代表视频标题", "播放量", "UP主", "证据链接", "备注",
]


# --------------------------------------------------------------------------
# 聚类：把视频归并到「梗名」
# --------------------------------------------------------------------------
def cluster_videos(videos: Iterable[VideoMeta]) -> dict[str, dict]:
    """term_norm -> {display, videos:[VideoMeta]}"""
    groups: dict[str, dict] = {}
    for v in videos:
        terms = extract_terms(v.title)
        for term in terms:
            key = normalize_term(term)
            if not key:
                continue
            g = groups.setdefault(key, {"display": term, "videos": []})
            g["videos"].append(v)
    return groups


_SENT_SPLIT = re.compile(r"[。！？!?\n\r；;]")


def _is_title_echo(flat: str, key: str) -> bool:
    """判断一句是不是把视频标题/梗名复述了一遍（“XX是什么梗【梗指南】”），不算使用原句。"""
    if not flat.startswith(key) or len(flat) > len(key) + 14:
        return False
    return any(w in flat for w in ("什么梗", "啥梗", "什么意思", "是什么意思"))


def collect_quotes(term: str, vids: list[VideoMeta], max_n: int = 3) -> str:
    """从弹幕 / 简介里捞「真的含这个梗的原句」。

    优先弹幕（观众实际怎么说），其次视频简介；都没有就返回空字符串。
    """
    key = normalize_term(term)
    if not key:
        return ""

    cands: list[tuple] = []  # (来源优先级, 是否只是复读, 长度, 文本, 来源名)
    for v in vids:
        for raw in v.danmaku_texts or []:
            s = (raw or "").strip()
            if not (2 <= len(s) <= 30):
                continue
            flat = s.replace(" ", "").lower()
            if key not in flat:
                continue
            if _is_title_echo(flat, key):
                continue
            # 整条就是梗名本身 -> 算“复读”，排在后面
            bare = 1 if flat.strip("！!~～?？。.") == key else 0
            cands.append((0, bare, len(s), s, "弹幕"))

        desc = (v.desc or "").strip()
        for s in _SENT_SPLIT.split(desc):
            s = s.strip()
            if not (5 <= len(s) <= 80):
                continue
            flat = s.replace(" ", "").lower()
            if key not in flat or _is_title_echo(flat, key):
                continue
            cands.append((1, 0, len(s), s, "简介"))

    picked: list[str] = []
    seen: set[str] = set()
    for _, _, _, text, src in sorted(cands, key=lambda x: (x[0], x[1], x[2])):
        norm = text.replace(" ", "").strip("。.！!")
        if norm in seen:
            continue
        seen.add(norm)
        picked.append(f"「{text}」（{src}）")
        if len(picked) >= max_n:
            break
    return " ｜ ".join(picked)


def _fmt_date(ts: int) -> str:
    return time.strftime("%Y-%m", time.localtime(ts)) if ts else ""


def build_record(term_display: str, vids: list[VideoMeta]) -> MemeRecord:
    vids = sorted(vids, key=lambda v: v.pubdate)
    first, last = vids[0], vids[-1]
    top = max(vids, key=lambda v: v.view or 0)
    rec = MemeRecord(
        term=term_display,
        quotes=collect_quotes(term_display, vids),
        video_count=len(vids),
        first_date=first.date_str,
        last_date=last.date_str,
        top_bvid=top.bvid,
        top_title=top.title,
        top_views=top.view,
        sources=[v.url for v in vids[:3]],
        accounts=sorted({v.author for v in vids if v.author}),
    )
    if len(vids) == 1:
        rec.popularity = f"{first.date_str} 前后（单条收录）"
    elif _fmt_date(first.pubdate) == _fmt_date(last.pubdate):
        rec.popularity = f"{_fmt_date(first.pubdate)}（{len(vids)} 条收录）"
    else:
        rec.popularity = (
            f"{_fmt_date(first.pubdate)} ~ {_fmt_date(last.pubdate)}"
            f"（{len(vids)} 条收录）"
        )
    return rec


# --------------------------------------------------------------------------
# 规则兜底
# --------------------------------------------------------------------------
def rule_extract(groups: dict[str, dict]) -> list[MemeRecord]:
    records = []
    for key, g in groups.items():
        rec = build_record(g["display"], g["videos"])
        rec.definition = ""
        rec.context = ""
        rec.age_group = UNKNOWN
        rec.origin = g["videos"][0].desc.strip()[:120] if g["videos"] else ""
        rec.platform = "B站/抖音/微博（待核）"
        rec.confidence = "低（未接大模型，仅标题+元数据）"
        records.append(rec)
    return sorted(records, key=lambda r: (-r.video_count, r.first_date))


# --------------------------------------------------------------------------
# LLM 抽取
# --------------------------------------------------------------------------
SYSTEM_PROMPT = (
    "你是网络流行语（梗）研究助理。用户会给你一批 B 站「梗科普」视频的结构化信息，"
    "每条包含：梗名、标题、发布日期、简介、标签、部分弹幕。\n"
    "请为每个梗输出一条 JSON 记录，字段如下：\n"
    '  "term": 梗名（沿用输入，可修正错别字）\n'
    '  "definition": 一句话释义（40 字内，说清「指什么」）\n'
    '  "context": 使用语境（30-60 字，说明什么场合、怎么用、什么语气）\n'
    '  "age_group": 主要使用/受众年龄段，从 "10-20" "18-25" "20-30" "全年龄" 中选择，'
    "无法判断填 \"未知\"\n"
    '  "popularity": 流行时间，格式如 "2024-03 起势，2024-05 出圈，2024-08 后回落"，'
    "只依据给出的发布日期与你的知识，不确定就写区间\n"
    '  "origin": 出处（人名/事件/平台/原视频），不确定填 "未知"\n'
    '  "platform": 主要传播平台，如 "抖音+B站"\n'
    '  "confidence": 你对本条的综合判断，"高"/"中"/"低"\n'
    '  "notes": 需要人工复核的点，没有则空字符串\n'
    "严格遵守：不知道就填 \"未知\"，绝对不要编造人物、日期、事件。"
    "只输出 JSON 数组，不要任何解释文字。"
)


class LLMExtractor:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-chat",
        batch_size: int = 8,
        temperature: float = 0.2,
        timeout: int = 120,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.batch_size = batch_size
        self.temperature = temperature
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update(
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        )

    def _payload(self, group_batch: list[tuple[str, dict]]) -> list[dict]:
        items = []
        for key, g in group_batch:
            vids = sorted(g["videos"], key=lambda v: v.pubdate)
            v = vids[0]
            danmaku = v.danmaku_texts or []
            sample = random.sample(danmaku, min(10, len(danmaku))) if danmaku else []
            items.append(
                {
                    "term": g["display"],
                    "title": v.title,
                    "date": v.date_str,
                    "desc": (v.desc or "")[:150],
                    "tags": v.tags[:6],
                    "danmaku": sample,
                    "video_count": len(vids),
                    "coverage": [x.date_str for x in vids[:5]],
                }
            )
        return items

    def _chat(self, items: list[dict]) -> list[dict]:
        user = (
            "请处理以下 %d 条梗，输出 JSON 数组：\n%s"
            % (len(items), json.dumps(items, ensure_ascii=False, indent=1))
        )
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
        }
        for attempt in range(3):
            try:
                r = self.s.post(
                    f"{self.base_url}/chat/completions",
                    json=body,
                    timeout=self.timeout,
                )
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                text = r.json()["choices"][0]["message"]["content"]
                return self._parse_json(text)
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    raise
                print(f"  ! LLM 调用失败，重试 {attempt + 1}/2: {exc}")
                time.sleep(3 * (attempt + 1))
        return []

    @staticmethod
    def _parse_json(text: str) -> list[dict]:
        text = text.strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end == -1:
            return []
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    def extract(self, groups: dict[str, dict]) -> list[MemeRecord]:
        ordered = sorted(
            groups.items(),
            key=lambda kv: (-len(kv[1]["videos"]), kv[1]["display"]),
        )
        results: dict[str, dict] = {}
        for i in range(0, len(ordered), self.batch_size):
            batch = ordered[i : i + self.batch_size]
            print(f"  · LLM 批次 {i // self.batch_size + 1}: {len(batch)} 条")
            try:
                out = self._chat(self._payload(batch))
            except Exception as exc:  # noqa: BLE001
                print(f"  ! 批次失败，跳过：{exc}")
                out = []
            for item in out:
                if isinstance(item, dict) and item.get("term"):
                    results[normalize_term(item["term"])] = item

        records: list[MemeRecord] = []
        for key, g in ordered:
            rec = build_record(g["display"], g["videos"])
            info = results.get(key) or results.get(normalize_term(g["display"])) or {}
            if info:
                rec.definition = str(info.get("definition", "")).strip()
                rec.context = str(info.get("context", "")).strip()
                rec.age_group = str(info.get("age_group", UNKNOWN)).strip() or UNKNOWN
                if info.get("popularity"):
                    rec.popularity = str(info["popularity"]).strip()
                rec.origin = str(info.get("origin", UNKNOWN)).strip() or UNKNOWN
                rec.platform = str(info.get("platform", "")).strip()
                rec.confidence = str(info.get("confidence", "")).strip()
                rec.notes = str(info.get("notes", "")).strip()
            else:
                rec.age_group = UNKNOWN
                rec.confidence = "低（模型未返回）"
            records.append(rec)
        return records


# --------------------------------------------------------------------------
# 人工复核回填
# --------------------------------------------------------------------------
OVERRIDABLE = ("definition", "context", "age_group", "popularity",
               "origin", "platform", "confidence", "notes")


def apply_overrides(records: list[MemeRecord], path: str) -> tuple[list[MemeRecord], int]:
    """用一份 JSON 覆盖/补全字段，用于人工复核或种子知识。

    文件格式：{"梗名": {"definition": "...", "context": "...", ...}}
    只覆盖非空值；命中不到的梗忽略。
    """
    import os

    if not path or not os.path.exists(path):
        return records, 0
    try:
        data = json.loads(open(path, encoding="utf-8").read())
    except Exception as exc:  # noqa: BLE001
        print(f"  ! 覆盖文件解析失败，已忽略：{exc}")
        return records, 0

    norm = {normalize_term(k): v for k, v in data.items() if isinstance(v, dict)}
    hit = 0
    for rec in records:
        patch = norm.get(normalize_term(rec.term))
        if not patch:
            continue
        hit += 1
        for field_name in OVERRIDABLE:
            val = patch.get(field_name)
            if isinstance(val, str) and val.strip():
                setattr(rec, field_name, val.strip())
        # 人工/种子知识至少算「中」
        if patch.get("confidence") is None and not patch.get("notes"):
            if rec.confidence.startswith("低"):
                rec.confidence = "中"
    return records, hit
