from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Iterable

import requests

from .config import Config
from .store import Store
from .text import canonical

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一名中文网络热梗编辑，负责给“热词雷达”做候选词复核。

任务：判断每个候选词是否值得作为“新词 / 网络热梗 / 流行语 / 圈层黑话 / 值得做内容选题的新表达”。

保留标准（宁多勿漏）：
- 新出现的词/短语、网络热梗、流行语、圈层黑话、生活方式新表达；
- 即使只在一条标题里出现，只要不是旧词/长期通用词，就保留；
- 不确定是否新词时，倾向保留，交给人工审核。

语义判断（重要）：
- 如果候选词在标题语境里表达的是本意/字面义，而不是新义/梗义，必须 keep=false，并标记 literal=true；
- 例如“定档”指电影定档、“A股/跌停”指股市、“幕后”指幕后人员，都属于本意用法；
- 只有被当作新词、新说法、梗、隐喻使用时才保留。

必须排除：
- 明确的老词、长期通用的普通名词/动词/形容词（如“短剧”“考编”“主播”“评论区”“幕后”）；
- 新闻事件词、时政/社会新闻主体；
- 人名、地名、机构名、作品名、品牌名；
- 博主名、网络ID、角色名、粉丝昵称；
- 没有标题上下文证据的生造缩写/拼接词、错切碎片；
- 平台名、榜单套话。

分词纠错：
- 如果候选是错误切分，请在 corrected 里给出正确写法（合并或拆分后的词）；没有就填 null。
- 例如 “city不city” 不应被拆成 “city” + “不city”。

只输出 JSON 数组，不要 Markdown、不要解释。数组元素格式：
{"term": "原候选词", "keep": true, "type": "热梗", "confidence": 0.92, "corrected": null, "literal": false, "reason": "不超过20字"}
{"term": "普通词", "keep": false, "type": "普通词", "confidence": 0.9, "corrected": null, "literal": true, "reason": "本意用法"}

硬性要求：
- confidence 必须是 0.6 到 1.0 之间的数字，不要填 0；
- term 必须原样返回候选词，不要改写；
- 只输出 JSON 数组，不要输出任何其它文字。
"""


class LLMError(RuntimeError):
    pass


SEGMENT_PROMPT = """你是中文分词与网络热词编辑。请对每条标题做语义分词，抽取其中值得进入“热词库”的词。

只丢弃这些：
- 旧词、常见词、已经进入日常词典的普通词；
- 普通名词/动词/形容词（如“短剧”“考编”“航天员”）；
- 新闻事件词、人名、地名、机构名、作品名、品牌名、博主ID、角色名；
- 平台名、榜单套话、纯数字、错切碎片。

保留这些（哪怕只出现一次）：
- 新词、网络热梗、流行语、梗句式、圈层黑话、生活方式新表达；
- 在标题里被当作“梗/新说法”使用的词或短语。

要求：
- 每条标题 0-5 个词，每词 2-10 个字；
- 只输出可以独立成立的“词/固定搭配/梗名”，不要输出句子片段；
- 不要输出包含“的/了/吗/呢/吧/一个/这个/那个/就是/真的/有点/想要/感觉”等虚词或口语填充的片段；
- 不要输出“暖到离谱”“想要一个深圳”这种程度补语/句子碎片；
- 保留标题里的原始写法，不要改写、不要翻译；
- 只输出 JSON 数组，不要 Markdown、不要解释。

好例子：飞学、belike、三蹦子、雪假、带壳宝宝、city不city、班味
坏例子：想要一个深圳（句子片段）、暖到离谱（程度补语）、短剧（普通词）

输出格式：
[{"id": 1, "terms": ["飞学", "belike"]}, {"id": 2, "terms": []}]
"""


def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        pass
    for pattern in (r"\[.*\]", r"\{.*\}"):
        match = re.search(pattern, text, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except ValueError:
                continue
    raise LLMError("LLM 返回内容不是合法 JSON")


class LLMClient:
    """OpenAI 兼容的 Chat Completions 客户端（DeepSeek / 通义 / 其他兼容网关）。"""

    def __init__(self, cfg: Config):
        self.base_url = str(cfg.get("llm.base_url", "https://api.deepseek.com")).rstrip("/")
        self.model = str(cfg.get("llm.model", "deepseek-chat"))
        self.timeout = int(cfg.get("llm.timeout", 90))
        self.batch_size = max(1, int(cfg.get("llm.batch_size", 12)))
        self.segment_batch_size = max(1, int(cfg.get("llm.segment_batch_size", 10)))
        key = str(cfg.get("llm.api_key") or "").strip()
        env_name = str(cfg.get("llm.api_key_env", "DEEPSEEK_API_KEY"))
        self.api_key = key or os.environ.get(env_name, "").strip()
        if not self.api_key:
            raise LLMError(f"未配置 LLM API Key：请在 config.yaml 的 llm.api_key 填写，或设置环境变量 {env_name}")

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.0, max_tokens: int = 1500) -> str:
        url = f"{self.base_url}/chat/completions"
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            raise LLMError(f"LLM 接口 HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"LLM 返回结构异常: {exc}") from exc

    def review(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for start in range(0, len(items), self.batch_size):
            batch = items[start : start + self.batch_size]
            payload = json.dumps(batch, ensure_ascii=False)
            content = self.chat(
                [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": "待复核候选词（JSON，含出现标题）：\n" + payload + "\n\n只输出 JSON 数组。",
                    },
                ]
            )
            parsed = _extract_json(content)
            if isinstance(parsed, dict):
                parsed = parsed.get("results") or parsed.get("items") or []
            if not isinstance(parsed, list):
                raise LLMError("LLM 返回的不是数组")
            results.extend(x for x in parsed if isinstance(x, dict))
            log.info("LLM 复核 %s/%s 个候选词", min(start + self.batch_size, len(items)), len(items))
        return results

    def segment(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """对标题做语义分词，返回 [{"id":1,"terms":[...]}]。单批失败会重试/跳过，不影响其他批次。"""
        results: list[dict[str, Any]] = []
        for start in range(0, len(rows), self.segment_batch_size):
            batch = rows[start : start + self.segment_batch_size]
            payload = json.dumps(batch, ensure_ascii=False)
            parsed: list[dict[str, Any]] = []
            for attempt, max_tokens in enumerate((3000, 4500), start=1):
                try:
                    content = self.chat(
                        [
                            {"role": "system", "content": SEGMENT_PROMPT},
                            {"role": "user", "content": "待分词标题（JSON）：\n" + payload + "\n\n只输出 JSON 数组。"},
                        ],
                        max_tokens=max_tokens,
                    )
                    if not (content or "").strip():
                        raise LLMError("LLM 返回为空")
                    data = _extract_json(content)
                    if isinstance(data, dict):
                        data = data.get("results") or data.get("items") or []
                    if not isinstance(data, list):
                        raise LLMError("LLM 分词返回的不是数组")
                    parsed = [x for x in data if isinstance(x, dict)]
                    break
                except Exception as exc:
                    log.warning("LLM 分词批次失败（第 %s/%s 批，尝试 %s）：%s", start // self.segment_batch_size + 1,
                                (len(rows) - 1) // self.segment_batch_size + 1, attempt, exc)
            results.extend(parsed)
            log.info("LLM 分词 %s/%s 条标题", min(start + self.segment_batch_size, len(rows)), len(rows))
        return results


def segment_titles(cfg: Config, items: Iterable[Any], client: LLMClient | None = None) -> dict[tuple[str, str], list[str]]:
    """返回 {(platform, item_id): [term, ...]}。"""
    items = list(items)
    if not items:
        return {}
    rows = [{"id": idx, "title": str(item["title"])[:120]} for idx, item in enumerate(items)]
    client = client or LLMClient(cfg)
    parsed = client.segment(rows)
    by_id = {int(x.get("id", -1)): x.get("terms") or [] for x in parsed if str(x.get("id", "")).isdigit()}

    out: dict[tuple[str, str], list[str]] = {}
    bad_parts = ("的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "一个", "这个", "那个",
                 "就是", "真的", "有点", "想要", "感觉", "我们", "你们", "他们")
    for idx, item in enumerate(items):
        terms: list[str] = []
        for raw in by_id.get(idx, []):
            term = str(raw).strip()
            if not (2 <= len(term) <= 10):
                continue
            if term.isdigit() or not any(ch.isalnum() for ch in term):
                continue
            if any(part in term for part in bad_parts):
                continue
            if term[0] in "想要感真太很好暖笑让给":
                continue
            if term not in terms:
                terms.append(term)
        if terms:
            out[(item["platform"], item["item_id"])] = terms[:5]
    return out


def extract_terms_for_date(cfg: Config, store: Store, run_date: str, client: LLMClient | None = None) -> int:
    """对某天的标题做 LLM 分词并入库；失败时返回 0，由调用方回退到 jieba。"""
    start = date.fromisoformat(run_date)
    items = store.items_between(run_date, (start + timedelta(days=1)).isoformat())
    if not items:
        return 0
    try:
        mapping = segment_titles(cfg, items, client=client)
    except Exception as exc:
        log.warning("LLM 分词失败（%s），本次回退到 jieba 候选", exc)
        return 0
    if not mapping:
        log.warning("LLM 分词没有产出任何词，本次回退到 jieba 候选")
        return 0

    now_iso = datetime.now().isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    for item in items:
        for term in mapping.get((item["platform"], item["item_id"]), []):
            rows.append(
                {
                    "run_date": run_date,
                    "platform": item["platform"],
                    "item_id": item["item_id"],
                    "term": term,
                    "confidence": 0.9,
                    "reason": "LLM 分词",
                    "created_at": now_iso,
                }
            )
    store.replace_llm_terms(run_date, rows)
    log.info("LLM 分词入库：%s 条标题 -> %s 个词", len(items), len(rows))
    return len(rows)


def _decode_titles(raw: Any, limit: int = 4) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(value, list):
        return []
    return [str(x)[:100] for x in value[:limit]]


def review_candidates(
    cfg: Config,
    rows: list[dict[str, Any]],
    client: LLMClient | None = None,
) -> list[dict[str, Any]]:
    """让 LLM 复核候选词；只保留 keep=true 且置信度达标的词。

    接口异常时按 llm.on_error 处理：keep=保留原列表（默认，保证自动化不中断），drop=返回空。
    """
    if not rows:
        return rows
    max_n = int(cfg.get("llm.max_candidates", 80))
    min_conf = float(cfg.get("llm.min_confidence", 0.6))
    rows = rows[:max_n]

    items = [
        {"term": row["term"], "titles": _decode_titles(row.get("sample_titles"))}
        for row in rows
    ]
    try:
        client = client or LLMClient(cfg)
        results = client.review(items)
    except Exception as exc:
        log.warning("LLM 复核跳过（%s）；按 llm.on_error=%s 处理", exc, cfg.get("llm.on_error", "keep"))
        if str(cfg.get("llm.on_error", "keep")).lower() == "drop":
            return []
        return rows

    verdict = {}
    for item in results:
        term = str(item.get("term") or "").strip()
        if term:
            verdict[term] = item

    kept: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        term = row["term"]
        info = verdict.get(term)
        if not info:
            log.info("LLM 未返回结果，默认丢弃：%s", term)
            continue
        keep = info.get("keep")
        if isinstance(keep, str):
            keep = keep.strip().lower() in ("true", "1", "yes", "y", "是")
        literal = info.get("literal")
        if isinstance(literal, str):
            literal = literal.strip().lower() in ("true", "1", "yes", "y", "是")
        sense = str(info.get("sense") or "")
        if literal or "本意" in sense or "字面" in sense:
            log.info("LLM 判定语境为本意/字面义，丢弃：%s（%s）", term, info.get("reason", ""))
            continue
        if not keep:
            log.info("LLM 判定不是新词/热梗，丢弃：%s（%s）", term, info.get("reason", ""))
            continue
        try:
            confidence = float(info.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence <= 0:
            # 模型偶发不填置信度，但明确 keep=true 时按及格线处理
            confidence = 0.7
        if confidence < min_conf:
            log.info("LLM 置信度不足，丢弃：%s（%.2f）", term, confidence)
            continue

        corrected = str(info.get("corrected") or "").strip()
        if corrected in ("", "null", "None", term):
            corrected = ""
        if corrected:
            titles = _decode_titles(row.get("sample_titles"))
            if not any(canonical(corrected) in canonical(t) for t in titles):
                log.info("LLM 纠错词在标题中无证据，忽略纠正：%s -> %s", term, corrected)
                corrected = ""
        final_term = corrected or term
        if final_term != term:
            log.info("LLM 纠正分词：%s -> %s", term, final_term)
            row = dict(row)
            row["term"] = final_term
            row["sample_titles"] = json.dumps(
                [final_term] + [t for t in _decode_titles(row.get("sample_titles")) if final_term not in t][:3],
                ensure_ascii=False,
            )
        if final_term in seen:
            if float(row.get("score") or 0) > float(seen[final_term].get("score") or 0):
                kept = [r for r in kept if r["term"] != final_term]
                kept.append(row)
                seen[final_term] = row
            continue
        seen[final_term] = row
        kept.append(row)

    kept.sort(key=lambda r: float(r.get("score") or 0), reverse=True)
    log.info("LLM 复核完成：%s -> %s 个候选", len(rows), len(kept))
    return kept
