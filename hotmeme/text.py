from __future__ import annotations

import html
import math
import re
import unicodedata
import warnings
from collections import Counter, defaultdict
from typing import Iterable

warnings.filterwarnings("ignore", message="pkg_resources is deprecated.*")

import jieba

from .stopwords import MEME_MARKERS, PLATFORM_WORDS, STOPWORDS

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SEG_RE = re.compile(r"[\u4e00-\u9fffa-zA-Z0-9]+")
TAG_RE = re.compile(r"<[^>]+>")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
AT_RE = re.compile(r"@[\w\u4e00-\u9fff\-]{1,30}")
HASH_RE = re.compile(r"#([^#\n]{1,40})#")
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u2b00-\u2bff\ufe0f\u200d]"
)
BAD_START = set("的了是在和与及或而但就都也还又很太更最没")
FUNC_EDGE = set(
    "的了是在和与及或而但这那有会就都也还又很太更最没把被给对从向以为所之其着过吗呢吧啊呀哦嗯"
    "个万名位条只辆家次年月日天岁元块米斤克吨秒分时届期批场部集"
)
COMMON_WORD_FREQ = 300

jieba.setLogLevel(20)
jieba.initialize()


def clean_text(text: str) -> str:
    if not text:
        return ""
    s = html.unescape(str(text))
    s = TAG_RE.sub(" ", s)
    s = HASH_RE.sub(r"\1", s)
    s = URL_RE.sub(" ", s)
    s = AT_RE.sub(" ", s)
    s = EMOJI_RE.sub(" ", s)
    s = unicodedata.normalize("NFKC", s)
    return s


def segments(text: str) -> list[str]:
    """把文本切成连续的中文/字母/数字片段，供 n-gram 统计使用。"""
    return [m.group(0) for m in SEG_RE.finditer(clean_text(text)) if len(m.group(0)) >= 2]


def canonical(text: str) -> str:
    """用于匹配的归一化形式：小写、去标点、保留中英文数字。"""
    s = unicodedata.normalize("NFKC", clean_text(text)).lower()
    return "".join(ch for ch in s if ch.isalnum())


def dict_freq(term: str) -> int:
    return int(jieba.dt.FREQ.get(term, 0))


def is_name_like(term: str) -> bool:
    """人名/地名/机构名通常不是梗，直接排除。"""
    import jieba.posseg as pseg

    flags = {pair.flag for pair in pseg.cut(term)}
    return bool(flags & {"nr", "ns", "nt", "nrt", "nrfg"})


def is_valid_term(term: str, max_len: int = 12, extra_stop: Iterable[str] = ()) -> bool:
    if not term:
        return False
    if len(term) < 2 or len(term) > max_len:
        return False
    if term in STOPWORDS or term.lower() in STOPWORDS or term in extra_stop or term in PLATFORM_WORDS:
        return False
    if term.isdigit() or len(set(term)) == 1:
        return False
    if not any(ch.isalnum() for ch in term):
        return False
    if not CJK_RE.search(term) and len(term) < 3:
        return False
    if term[0] in BAD_START or term[0] in FUNC_EDGE or term[-1] in FUNC_EDGE:
        return False
    digits = sum(ch.isdigit() for ch in term)
    if digits and digits / len(term) > 0.2:
        return False
    return True


def is_common_word(term: str, threshold: int = COMMON_WORD_FREQ) -> bool:
    """词典里高频出现的通用词，通常不是新梗。"""
    return dict_freq(term) >= threshold and meme_score(term) == 0


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for tok in jieba.lcut(clean_text(text)):
        tok = tok.strip()
        if tok and is_valid_term(tok):
            out.append(tok)
    return out


def _entropy(counter: Counter) -> float:
    total = sum(counter.values())
    if total <= 0:
        return 0.0
    return -sum((v / total) * math.log2(v / total) for v in counter.values() if v > 0)


def _min_pmi(term: str, freq: Counter, total_chars: int) -> float:
    """取所有切分方式中最小的 PMI，衡量词的内部凝聚度。"""
    c = freq.get(term, 0)
    if c <= 0 or total_chars <= 0:
        return 0.0
    values: list[float] = []
    for i in range(1, len(term)):
        a, b = term[:i], term[i:]
        fa, fb = freq.get(a, 0), freq.get(b, 0)
        if fa > 0 and fb > 0:
            values.append(math.log2((c * total_chars) / (fa * fb)))
    return min(values) if values else math.log2(1 + c)


def discover_ngrams(
    texts: Iterable[str],
    *,
    min_freq: int = 2,
    min_len: int = 2,
    max_len: int = 12,
    extra_stop: Iterable[str] = (),
    limit: int = 6000,
) -> list[dict]:
    """无监督新词发现：词频 + 左右邻接熵 + PMI 凝聚度。

    返回按得分降序的候选词列表，每项含 term/freq/pmi/entropy/score。
    """
    freq: Counter[str] = Counter()
    left: dict[str, Counter] = defaultdict(Counter)
    right: dict[str, Counter] = defaultdict(Counter)
    total_chars = 0

    for text in texts:
        for seg in segments(text):
            total_chars += len(seg)
            L = len(seg)
            for n in range(min_len, min(max_len, L) + 1):
                for i in range(L - n + 1):
                    if seg[i] in FUNC_EDGE or seg[i + n - 1] in FUNC_EDGE:
                        continue
                    gram = seg[i : i + n]
                    freq[gram] += 1
                    left[gram][seg[i - 1] if i > 0 else "^"] += 1
                    right[gram][seg[i + n] if i + n < L else "$"] += 1

    extra = set(extra_stop)
    results: list[dict] = []
    for gram, count in freq.items():
        if count < min_freq:
            continue
        if not is_valid_term(gram, max_len=max_len, extra_stop=extra):
            continue
        pmi = _min_pmi(gram, freq, total_chars)
        if pmi <= 0.6:
            continue
        ent = min(_entropy(left[gram]), _entropy(right[gram]))
        if ent <= 0.0:
            continue
        score = math.log1p(count) * pmi * (0.5 + min(ent, 2.2))
        results.append(
            {"term": gram, "freq": count, "pmi": round(pmi, 3), "entropy": round(ent, 3), "score": score}
        )

    results.sort(key=lambda r: r["score"], reverse=True)
    return results[:limit]


NEWS_CUES = (
    "报名", "考试", "笔试", "面试", "成绩", "录取", "招聘", "公告", "通报", "回应",
    "官方", "举行", "召开", "开幕", "闭幕", "发布", "政策", "通知", "规定", "记者",
    "报道", "亿元", "万元", "同比", "增长", "下降", "上涨", "签约", "合作", "项目",
    "建设", "开工", "竣工", "通车", "论坛", "会议", "调研", "考察", "部署", "要求",
    "强调", "判决", "警方", "调查", "事故", "救援", "医院", "法院", "政府", "部门",
)

MEME_CUES = (
    "笑死", "谁懂", "离谱", "抽象", "整活", "吐槽", "评论区", "梗", "哈哈", "救命",
    "绷不住", "破防", "无语", "主打", "一整个", "确实", "有点", "属于是", "建议",
    "真的会", "谁敢信", "不懂就问", "在线等", "家人们", "姐妹们", "兄弟们", "打工",
    "上班", "牛马", "吗喽", "松弛", "内耗", "躺平", "摆烂", "发疯", "确诊", "偷感",
)


def meme_score(term: str) -> float:
    low = term.lower()
    return 1.0 if any(marker in low for marker in MEME_MARKERS) else 0.0


def truncate(text: str, limit: int = 80) -> str:
    s = re.sub(r"\s+", " ", clean_text(text)).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"
