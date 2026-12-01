from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from .config import Config
from .old_words import is_old_word
from .store import Store, dump_json
from .text import (
    MEME_CUES,
    NEWS_CUES,
    canonical,
    dict_freq,
    discover_ngrams,
    is_common_word,
    is_name_like,
    meme_score,
    tokenize,
    truncate,
)


def item_text(item: Any) -> str:
    """标题 + 采集时附带的摘要，让短标题也能提供上下文。"""
    text = item["title"] or ""
    raw = item["extra"]
    if raw:
        try:
            extra = json.loads(raw)
        except (ValueError, TypeError):
            extra = {}
        snippet = str(extra.get("snippet") or extra.get("content") or "").strip()
        if snippet:
            text = f"{text}。{snippet}"
    return text


# ---------------- 日期工具 ----------------
def week_label(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=7)


def parse_week(label: str) -> tuple[date, date]:
    monday = datetime.strptime(label + "-1", "%G-W%V-%u").date()
    return monday, monday + timedelta(days=7)


def shift_week(label: str, weeks: int) -> str:
    monday, _ = parse_week(label)
    return week_label(monday + timedelta(days=7 * weeks))


def week_days(start: date, end: date) -> int:
    return max(1, (end - start).days)


# ---------------- 每日词表 ----------------
def build_daily_terms(store: Store, run_date: str, cfg: Config) -> list[dict[str, Any]]:
    day = date.fromisoformat(run_date)
    next_day = day + timedelta(days=1)
    items = store.items_between(run_date, next_day.isoformat())
    term_rows = store.llm_terms_between(run_date, next_day.isoformat())

    by_platform: dict[str, list[Any]] = defaultdict(list)
    for item in items:
        by_platform[item["platform"]].append(item)

    rows: list[dict[str, Any]] = []
    if term_rows:
        # 有 HanLP/LLM 词表时，每日热词以词表为准
        per_platform: dict[str, Counter[str]] = defaultdict(Counter)
        per_doc: dict[str, Counter[str]] = defaultdict(Counter)
        for row in term_rows:
            per_platform[row["platform"]][row["term"]] += 1
            per_doc[row["platform"]][row["term"]] += 1
        for platform, counts in per_platform.items():
            for term, freq in counts.most_common(300):
                rows.append(
                    {
                        "run_date": run_date,
                        "platform": platform,
                        "term": term,
                        "freq": int(freq),
                        "doc_freq": int(per_doc[platform][term]),
                        "weight": float(freq),
                    }
                )
        store.replace_daily_terms(run_date, rows)
        return rows

    for platform, plist in by_platform.items():
        counts: Counter[str] = Counter()
        doc_freq: Counter[str] = Counter()
        weight: Counter[str] = Counter()
        for item in plist:
            terms = set(tokenize(item_text(item)))
            boost = 1.0 + math.log1p(float(item["hot_value"] or 0) / 1000.0)
            for term in terms:
                doc_freq[term] += 1
                weight[term] += boost
            counts.update(tokenize(item_text(item)))
        ranked = sorted(counts.items(), key=lambda kv: (weight[kv[0]], kv[1]), reverse=True)[:300]
        for term, freq in ranked:
            if freq < 1:
                continue
            rows.append(
                {
                    "run_date": run_date,
                    "platform": platform,
                    "term": term,
                    "freq": int(freq),
                    "doc_freq": int(doc_freq[term]),
                    "weight": round(float(weight[term]), 3),
                }
            )

    store.replace_daily_terms(run_date, rows)
    return rows


# ---------------- 周度候选热梗 ----------------
def build_candidates(store: Store, week: str, cfg: Config, day: str | None = None) -> list[dict[str, Any]]:
    if day:
        start_d = date.fromisoformat(day)
        end_d = start_d + timedelta(days=1)
    else:
        start_d, end_d = parse_week(week)
    start, end = start_d.isoformat(), end_d.isoformat()
    items = store.items_between(start, end)
    if not items:
        return []

    max_len = int(cfg.get("analysis.max_term_len", 8))
    extra_stop = set(cfg.get("analysis.extra_stopwords", []) or [])
    min_freq = int(cfg.get("analysis.min_freq", 3))
    min_doc = int(cfg.get("analysis.min_doc_freq", 2))
    min_platforms = int(cfg.get("analysis.min_platforms", 1))

    titles: list[str] = []
    platforms: set[str] = set()
    canon_pairs: list[tuple[str, str, str]] = []
    for item in items:
        text = item_text(item)
        titles.append(text)
        platforms.add(item["platform"])
        canon_pairs.append((item["platform"], canonical(text), text))
    total_platforms = max(1, len(platforms))

    # 1) 分词词表
    token_freq: Counter[str] = Counter()
    token_doc: Counter[str] = Counter()
    token_platforms: dict[str, set[str]] = defaultdict(set)
    term_titles: dict[str, list[str]] = defaultdict(list)
    for item in items:
        text = item_text(item)
        seen: set[str] = set()
        for term in tokenize(text):
            token_freq[term] += 1
            if term not in seen:
                token_doc[term] += 1
                seen.add(term)
                if len(term_titles[term]) < 6:
                    term_titles[term].append(truncate(item["title"], 90))
            token_platforms[term].add(item["platform"])

    # 2) 新词发现（n-gram）
    ngrams = discover_ngrams(
        titles,
        min_freq=min_freq,
        min_len=2,
        max_len=max_len,
        extra_stop=extra_stop,
    )

    stats: dict[str, dict[str, Any]] = {}
    for term, freq in token_freq.items():
        stats[term] = {
            "term": term,
            "freq": int(freq),
            "doc_freq": int(token_doc[term]),
            "platforms": set(token_platforms[term]),
            "pmi": 0.0,
            "entropy": 0.0,
            "source": "token",
        }

    for row in ngrams:
        term = row["term"]
        doc = 0
        plats: set[str] = set()
        hits: list[str] = []
        for platform, ctitle, otitle in canon_pairs:
            if term in ctitle:
                doc += 1
                plats.add(platform)
                if len(hits) < 5:
                    hits.append(truncate(otitle, 90))
        if doc < min_doc:
            continue
        if term in stats and stats[term]["freq"] >= row["freq"]:
            continue
        stats[term] = {
            "term": term,
            "freq": int(row["freq"]),
            "doc_freq": int(doc),
            "platforms": plats,
            "pmi": float(row["pmi"]),
            "entropy": float(row["entropy"]),
            "source": "ngram",
            "titles": hits,
        }

    # 梗词通常比它的组成词更长：如 city不city 应优先于 city
    for term in [t for t, s in stats.items() if s.get("source") == "ngram" and meme_score(t) > 0]:
        for shorter in [x for x in stats if x != term and len(x) >= 2 and x in term]:
            if stats[shorter].get("source") == "token" and stats[term]["freq"] >= 0.4 * stats[shorter]["freq"]:
                stats.pop(shorter, None)

    # 优先使用 HanLP（或 LLM）的分词结果；没有时回退到 jieba
    use_term_rows = bool(cfg.get("hanlp.enabled")) or (
        cfg.get("llm.enabled") and str(cfg.get("llm.mode", "segment")) == "segment"
    )
    llm_rows = store.llm_terms_between(start, end) if use_term_rows else []
    if llm_rows:
        item_titles = {(it["platform"], it["item_id"]): (it["title"] or "") for it in items}
        stats = {}
        term_titles = defaultdict(list)
        for row in llm_rows:
            term = row["term"]
            stat = stats.setdefault(
                term,
                {
                    "term": term,
                    "freq": 0,
                    "doc_freq": 0,
                    "platforms": set(),
                    "pmi": 0.0,
                    "entropy": 0.0,
                    "source": "llm",
                    "titles": [],
                },
            )
            stat["freq"] += 1
            stat["doc_freq"] += 1
            stat["platforms"].add(row["platform"])
            title = item_titles.get((row["platform"], row["item_id"]), "")
            if title:
                if len(term_titles[term]) < 6:
                    term_titles[term].append(truncate(title, 90))
                if len(stat["titles"]) < 5:
                    stat["titles"].append(truncate(title, 90))

    candidates = (
        [
            s
            for s in stats.values()
            if s["freq"] >= min_freq
            and s["doc_freq"] >= min_doc
            and len(s["platforms"]) >= min_platforms
            and len(s["term"]) >= 2
            and not is_old_word(s["term"])
            and not is_name_like(s["term"])
        ]
        if llm_rows
        else [
            s
            for s in stats.values()
            if s["freq"] >= min_freq
            and s["doc_freq"] >= min_doc
            and len(s["platforms"]) >= min_platforms
            and not is_name_like(s["term"])
            and not is_common_word(s["term"])
        ]
    )
    if not candidates:
        return []

    for cand in candidates:
        cand["oov"] = 1.0 if dict_freq(cand["term"]) == 0 else 0.0

    # 3) 与历史基线对比，计算新词度 / 增幅
    baseline_weeks = int(cfg.get("analysis.baseline_weeks", 4))
    baseline_start = start_d - timedelta(days=7 * baseline_weeks)
    baseline_items = store.items_between(baseline_start.isoformat(), start)
    baseline_titles = [canonical(it["title"] or "") for it in baseline_items]
    baseline_days = week_days(baseline_start, start_d)
    current_days = week_days(start_d, end_d)

    title_flags = []
    for _, ctitle, _ in canon_pairs:
        title_flags.append(
            (ctitle, any(cue in ctitle for cue in NEWS_CUES), any(cue in ctitle for cue in MEME_CUES))
        )

    for cand in candidates:
        term = cand["term"]
        if baseline_titles:
            b_doc = sum(1 for t in baseline_titles if term in t)
        else:
            b_doc = 0
        cand["baseline_doc"] = b_doc
        cand["novelty"] = 1.0 if b_doc == 0 else max(0.0, 1.0 - b_doc / (b_doc + cand["doc_freq"]))
        rate_now = cand["doc_freq"] / current_days
        rate_base = b_doc / baseline_days if baseline_days else 0.0
        cand["burst"] = min(5.0, rate_now / (rate_base + 0.05))
        if not baseline_titles:
            cand["burst"] = 2.0
            # 冷启动没有历史基线时，用“词典未登录”区分新词与已知词，避免所有词新词度都=1
            cand["novelty"] = 1.0 if cand.get("oov", 0) > 0 else 0.35

        ctx = news_hits = meme_hits = 0
        for ctitle, has_news, has_meme in title_flags:
            if term in ctitle:
                ctx += 1
                news_hits += int(has_news)
                meme_hits += int(has_meme)
        cand["news_ratio"] = news_hits / ctx if ctx else 0.0
        cand["meme_ratio"] = meme_hits / ctx if ctx else 0.0

    max_freq = max(c["freq"] for c in candidates)
    max_log = math.log1p(max_freq)
    top_n = int(cfg.get("analysis.top_candidates", 12))

    for cand in candidates:
        freq_norm = math.log1p(cand["freq"]) / max_log if max_log else 0.0
        plat_norm = (len(cand["platforms"]) - 1) / max(1, total_platforms - 1)
        burst_norm = min(cand["burst"], 5.0) / 5.0
        cand["marker"] = meme_score(cand["term"])
        cand["meme"] = max(cand["marker"], 1.0 if cand["meme_ratio"] >= 0.34 else 0.0)
        cand["cohesion"] = round(min(1.0, cand["pmi"] / 8.0) if cand["pmi"] else 0.0, 3)
        w = cfg.get("analysis.weights", {}) or {}
        score = (
            float(w.get("freq", 0.28)) * freq_norm
            + float(w.get("platform", 0.18)) * plat_norm
            + float(w.get("novelty", 0.25)) * cand["novelty"]
            + float(w.get("burst", 0.08)) * burst_norm
            + float(w.get("meme", 0.13)) * cand["meme"]
            + float(w.get("oov", 0.08)) * cand["oov"]
        )
        if cand["news_ratio"] >= 0.6:
            score *= 0.6
        cand["score"] = round(score, 4)

    # 冷启动（无历史基线）时只保留“梗特征”候选，避免退化成新闻热词榜
    has_baseline = bool(baseline_titles)
    if llm_rows:
        # LLM 已经做过“只丢旧词”的筛选，这里不再用启发式门槛二次过滤
        gated = candidates
    elif has_baseline:
        gated = [
            c
            for c in candidates
            if (
                c["meme"] > 0
                or (c["novelty"] >= 0.5 and c["doc_freq"] >= 2)
                or len(c["platforms"]) >= 3
            )
            and c["news_ratio"] < 0.75
        ]
    else:
        gated = [c for c in candidates if c["marker"] > 0 and c["news_ratio"] < 0.6]
    if not llm_rows and len(gated) < min(3, top_n):
        seen_ids = {id(c) for c in gated}
        extras = [c for c in candidates if id(c) not in seen_ids][: max(0, min(3, top_n) - len(gated))]
        for cand in extras:
            cand["fallback"] = True
            gated.append(cand)
    if gated:
        candidates = gated

    candidates.sort(key=lambda c: (c["score"], c["freq"]), reverse=True)

    # 4) 去重叠：保留得分更高的长词
    kept: list[dict[str, Any]] = []
    for cand in candidates:
        term = cand["term"]
        redundant = False
        for k in kept:
            if term == k["term"]:
                redundant = True
                break
            if term in k["term"] and k["freq"] >= 0.5 * cand["freq"]:
                redundant = True
                break
            if k["term"] in term and cand["freq"] <= 0.8 * k["freq"] and cand["marker"] == 0:
                redundant = True
                break
        if not redundant:
            kept.append(cand)
        if len(kept) >= int(cfg.get("analysis.top_candidates", 12)) * 2:
            break

    top_n = int(cfg.get("analysis.top_candidates", 12))
    kept = kept[:top_n]

    now_iso = datetime.now().isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []
    for cand in kept:
        term = cand["term"]
        sample = term_titles.get(term) or []
        if not sample:
            sample = list(stats[term].get("titles", []))[:5]
        rows.append(
            {
                "week": week,
                "term": term,
                "score": cand["score"],
                "freq": cand["freq"],
                "doc_freq": cand["doc_freq"],
                "platform_count": len(cand["platforms"]),
                "platforms": dump_json(sorted(cand["platforms"])),
                "novelty": round(cand["novelty"], 3),
                "burst": round(cand["burst"], 3),
                "cohesion": cand["cohesion"],
                "sample_titles": dump_json(sample[:5]),
                "example_count": 0,
                "is_fallback": 1 if cand.get("fallback") else 0,
                "created_at": now_iso,
            }
        )
    return rows
