from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Iterable

import requests

from .config import Config

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一名中文网络热梗编辑，负责给“热词雷达”做候选词复核。

任务：判断每个候选词是否值得作为“新词 / 网络热梗 / 流行语 / 圈层黑话 / 值得做内容选题的新表达”。

保留标准：
- 新出现的网络流行语、热梗、梗句式、圈层黑话、生活方式新词；
- 在标题里明显被当作“梗”或“新说法”使用，而不是普通叙述。

必须排除：
- 新闻事件词、时政/社会新闻主体；
- 人名、地名、机构名、作品名、品牌名、产品名；
- 普通名词/动词/形容词（如“短剧”“考编”“主播”）；
- 分词错误产生的碎片（如“个充电”“不印”“考完”）；
- 平台名、榜单套话。

分词纠错：
- 如果候选是错误切分，请在 corrected 里给出正确写法（合并或拆分后的词）；没有就填 null。
- 例如 “city不city” 不应被拆成 “city” + “不city”。

只输出 JSON 数组，不要 Markdown、不要解释。数组元素格式：
{"term": "原候选词", "keep": true/false, "type": "新词|热梗|普通词|新闻词|人名|错切", "confidence": 0.0, "corrected": null, "reason": "不超过20字"}
"""


class LLMError(RuntimeError):
    pass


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
        key = str(cfg.get("llm.api_key") or "").strip()
        env_name = str(cfg.get("llm.api_key_env", "DEEPSEEK_API_KEY"))
        self.api_key = key or os.environ.get(env_name, "").strip()
        if not self.api_key:
            raise LLMError(f"未配置 LLM API Key：请在 config.yaml 的 llm.api_key 填写，或设置环境变量 {env_name}")

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.1, max_tokens: int = 1500) -> str:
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
        log.error("LLM 复核失败：%s", exc)
        if str(cfg.get("llm.on_error", "keep")).lower() == "drop":
            return []
        log.warning("按 llm.on_error=keep 保留原候选")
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
        if not info.get("keep"):
            log.info("LLM 判定不是新词/热梗，丢弃：%s（%s）", term, info.get("reason", ""))
            continue
        try:
            confidence = float(info.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < min_conf:
            log.info("LLM 置信度不足，丢弃：%s（%.2f）", term, confidence)
            continue

        corrected = str(info.get("corrected") or "").strip()
        final_term = corrected if corrected and corrected != "null" else term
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
