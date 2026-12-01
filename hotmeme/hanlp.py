from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Iterable

import requests

from .config import Config
from .old_words import is_old_word, load_extra_old_words
from .store import Store
from .text import is_common_word, is_valid_term

log = logging.getLogger(__name__)

load_extra_old_words()


class HanLPError(RuntimeError):
    pass


class HanLPClient:
    """HanLP Cloud RESTful API（Basic 认证，支持批量分词与批量情感）。"""

    def __init__(self, cfg: Config):
        self.base_url = str(cfg.get("hanlp.base_url", "https://www.hanlp.com/hanlp/v21/redirect")).rstrip("/")
        self.timeout = int(cfg.get("hanlp.timeout", 60))
        self.batch_size = max(1, int(cfg.get("hanlp.batch_size", 50)))
        auth = str(cfg.get("hanlp.auth") or "").strip()
        env_name = str(cfg.get("hanlp.auth_env", "HANLP_AUTH"))
        self.auth = auth or os.environ.get(env_name, "").strip()
        if not self.auth:
            raise HanLPError(f"未配置 HanLP auth：请在 .env 设置 {env_name}，或填写 config.yaml 的 hanlp.auth")

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Authorization": f"Basic {self.auth}", "Content-Type": "application/json"}
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=self.timeout)
                if resp.status_code == 429:
                    raise HanLPError("HanLP 限流 429")
                if resp.status_code >= 400:
                    raise HanLPError(f"HanLP HTTP {resp.status_code}: {resp.text[:200]}")
                return resp.json()
            except (requests.RequestException, HanLPError, ValueError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        raise HanLPError(f"HanLP 请求失败 {path}: {last_error}")

    def _chunks(self, values: list[str]) -> Iterable[list[str]]:
        for start in range(0, len(values), self.batch_size):
            yield values[start : start + self.batch_size]

    def tokens(self, texts: list[str]) -> list[list[str]]:
        return [row["tokens"] for row in self.analyze(texts)]

    def analyze(self, texts: list[str]) -> list[dict[str, Any]]:
        """返回每条文本的 tokens、pos/ctb、实体 token 下标。"""
        out: list[dict[str, Any]] = []
        for chunk in self._chunks(texts):
            data = self._post("/parse", {"text": chunk, "tasks": ["tok", "pos/ctb", "ner/msra"], "language": "zh"})
            token_lists = data.get("tok/fine") if isinstance(data, dict) else None
            pos_lists = data.get("pos/ctb") if isinstance(data, dict) else None
            ner_lists = data.get("ner/msra") if isinstance(data, dict) else None
            if not isinstance(token_lists, list):
                raise HanLPError(f"HanLP 分词返回异常: {str(data)[:200]}")
            if token_lists and isinstance(token_lists[0], str):
                token_lists = [token_lists]
                pos_lists = [pos_lists] if pos_lists else [[]]
                ner_lists = [ner_lists] if ner_lists else [[]]
            for idx, toks in enumerate(token_lists):
                pos = pos_lists[idx] if pos_lists and idx < len(pos_lists) else []
                entities = ner_lists[idx] if ner_lists and idx < len(ner_lists) else []
                entity_idx: set[int] = set()
                for ent in entities or []:
                    if not isinstance(ent, (list, tuple)) or len(ent) < 4:
                        continue
                    if str(ent[1]).upper() in ("PERSON", "LOCATION", "ORGANIZATION"):
                        entity_idx.update(range(int(ent[2]), int(ent[3])))
                out.append({"tokens": [str(t) for t in toks], "pos": [str(p) for p in pos], "entity_idx": entity_idx})
        return out

    def sentiment(self, texts: list[str]) -> list[float]:
        out: list[float] = []
        for chunk in self._chunks(texts):
            data = self._post("/sentiment_analysis", {"text": chunk, "language": "zh"})
            values = data if isinstance(data, list) else [data]
            for value in values:
                try:
                    out.append(float(value))
                except (TypeError, ValueError):
                    out.append(0.0)
        return out


def extract_hanlp_terms_for_date(cfg: Config, store: Store, run_date: str, client: HanLPClient | None = None) -> int:
    """用 HanLP 对当天标题分词，保留所有非旧词/非停用词的词，并记录来源语境。"""
    start = date.fromisoformat(run_date)
    items = store.items_between(run_date, (start + timedelta(days=1)).isoformat())
    if not items:
        return 0
    try:
        client = client or HanLPClient(cfg)
        analyses = client.analyze([item["title"] or "" for item in items])
    except Exception as exc:
        log.warning("HanLP 分词失败（%s），本次回退到 jieba 候选", exc)
        return 0

    now_iso = datetime.now().isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    for item, analysis in zip(items, analyses):
        seen: set[str] = set()
        tokens = analysis["tokens"]
        pos = analysis["pos"]
        entity_idx = analysis["entity_idx"]
        for idx, raw in enumerate(tokens):
            term = str(raw).strip()
            if term in seen or not is_valid_term(term):
                continue
            tag = (pos[idx] if idx < len(pos) else "").upper()
            if tag.startswith(("NR", "NS", "NT", "NZ")) or idx in entity_idx:
                continue
            if is_old_word(term) or is_common_word(term):
                continue
            seen.add(term)
            rows.append(
                {
                    "run_date": run_date,
                    "platform": item["platform"],
                    "item_id": item["item_id"],
                    "term": term,
                    "confidence": 1.0,
                    "reason": "HanLP 分词",
                    "created_at": now_iso,
                }
            )
    store.replace_llm_terms(run_date, rows)
    log.info("HanLP 分词入库：%s 条标题 -> %s 个词", len(items), len(rows))
    return len(rows)


def annotate_sentiment(cfg: Config, examples: list[dict[str, Any]], client: HanLPClient | None = None) -> list[dict[str, Any]]:
    """给用例批量标注情感极性（-1 负面 ~ 1 正面）。"""
    if not examples:
        return examples
    try:
        client = client or HanLPClient(cfg)
        texts = [f"{e.get('title', '')} {e.get('snippet', '')}".strip()[:400] for e in examples]
        scores = client.sentiment(texts)
        for example, score in zip(examples, scores):
            example["sentiment"] = round(float(score), 4)
    except Exception as exc:
        log.warning("HanLP 情感标注失败：%s", exc)
        for example in examples:
            example.setdefault("sentiment", None)
    return examples
