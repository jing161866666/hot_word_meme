"""CLI 入口。

用法示例：
    python main.py fetch  --detail-limit 60        # 抓合集索引 + 前 60 条视频详情
    python main.py build                            # 抽取 + 生成表格
    python main.py all    --detail-limit 60         # 一条龙
    python main.py fetch  --bvid-file my_bv.txt     # 只给了 BV 列表时
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

# Windows 控制台中文输出
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from meme_digger.bili import BiliClient, BiliError, VideoMeta, parse_bvid_list
from meme_digger.extract import (
    HEADERS,
    LLMExtractor,
    apply_overrides,
    cluster_videos,
    rule_extract,
)
from meme_digger.report import write_csv, write_excel, write_markdown

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = ROOT / "output"


def load_config(path: Path) -> dict:
    if not path.exists():
        example = ROOT / "config.example.json"
        if example.exists():
            print(f"! 未找到 {path.name}，使用 config.example.json 的默认值")
            return json.loads(example.read_text(encoding="utf-8"))
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def get_client(cfg: dict) -> BiliClient:
    crawl = cfg.get("crawl", {})
    return BiliClient(
        cookie=crawl.get("cookie", "") or "",
        delay=float(crawl.get("delay", 0.7)),
        cache_dir=DATA / "cache",
    )


# --------------------------------------------------------------------------
def cmd_fetch(args, cfg: dict) -> None:
    client = get_client(cfg)
    if getattr(args, "refresh", False):
        n = client.clear_cache(["collections_", "archives_", "allvideos_", "card_", "space_"])
        print(f"已清空索引缓存 {n} 个文件，强制重新拉取")
    accounts = cfg.get("accounts", [])
    DATA.mkdir(parents=True, exist_ok=True)

    index_all: list[dict] = []
    account_info: list[dict] = []

    # 1) 账号 + 合集索引（很便宜，几乎可以全量）
    for acc in accounts:
        mid = int(acc["mid"])
        print(f"\n=== {acc.get('name') or mid} (UID {mid}) ===")
        try:
            info = client.user_card(mid)
        except BiliError as exc:
            print(f"  账号信息获取失败：{exc}")
            info = {"mid": mid, "name": acc.get("name", str(mid)), "fans": 0,
                    "sign": "", "archive_count": 0}
        print(f"  昵称：{info['name']}  粉丝：{info['fans']:,}")
        cols = client.collections(mid)
        for c in cols:
            print(f"  合集：{c['name']}  {c['total']} 条")
        vids = client.all_videos(mid)
        print(f"  合集内视频去重后：{len(vids)} 条")
        for v in vids:
            v["account"] = info["name"]
            v["mid"] = mid
        index_all.extend(vids)
        info["collected"] = len(vids)
        account_info.append(info)

    (DATA / "index.json").write_text(
        json.dumps(index_all, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (DATA / "accounts.json").write_text(
        json.dumps(account_info, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    # 2) 与上次结果比对，识别新视频（增量更新）
    existing = load_existing()
    known = set(existing)
    new_items = [v for v in index_all if v["bvid"] not in known]
    if new_items:
        print(f"\n发现新视频 {len(new_items)} 条（已有 {len(known)} 条）")
    else:
        print(f"\n没有新视频（已有 {len(known)} 条）")

    # 3) 决定要抓详情的 BV
    limit = args.detail_limit
    if limit is None:
        limit = int(cfg.get("crawl", {}).get("detail_limit", 120))

    bvids = [b.strip() for b in (args.bvid or []) if b.strip()]
    if args.bvid_file:
        bvids += parse_bvid_list(Path(args.bvid_file).read_text(encoding="utf-8"))

    if bvids:
        targets = [{"bvid": b, "title": "", "pubdate": 0, "collections": []}
                   for b in dict.fromkeys(bvids)]
        print(f"\n按指定 BV 抓取 {len(targets)} 条")
    elif new_items:
        # 增量模式：只抓新视频，且新视频一律全抓
        targets = sorted(new_items, key=lambda x: x["pubdate"], reverse=True)
        if limit and limit > 0 and len(targets) > limit:
            targets = targets[:limit]
        print(f"\n待抓详情：{len(targets)} 条（新视频）")
    else:
        ordered = sorted(index_all, key=lambda x: x["pubdate"], reverse=True)
        if limit and limit > 0:
            # 无新视频时，按 70% 最近 + 30% 随机 回填历史
            recent = ordered[: int(limit * 0.7)]
            pool = ordered[int(limit * 0.7):]
            extra = random.sample(pool, min(len(pool), limit - len(recent)))
            targets = recent + extra
            targets.sort(key=lambda x: x["pubdate"], reverse=True)
        else:
            targets = []  # limit=0 且无新视频 -> 不回填，适合每日定时任务
        print(f"\n待抓详情：{len(targets)} 条（回填模式）")

    # 3) 逐条抓详情
    with_danmaku = bool(getattr(args, "with_danmaku", False))
    with_sub = bool(cfg.get("crawl", {}).get("cookie")) and not args.no_subtitle
    videos: list[VideoMeta] = []
    t0 = time.time()
    for i, item in enumerate(targets, start=1):
        bv = item["bvid"]
        try:
            meta = client.video(bv, with_danmaku=with_danmaku, with_subtitle=with_sub)
        except BiliError as exc:
            print(f"  [{i}/{len(targets)}] {bv} 失败：{exc}")
            continue
        if not meta.pubdate and item.get("pubdate"):
            meta.pubdate = item["pubdate"]
        meta.collections = item.get("collections", [])
        videos.append(meta)
        if i % 10 == 0 or i == len(targets):
            rate = i / max(time.time() - t0, 1e-6)
            print(f"  [{i}/{len(targets)}] {bv} {meta.title[:26]} "
                  f"({rate:.1f} 条/秒)", flush=True)

    merged_map = dict(existing)
    for v in videos:
        merged_map[v.bvid] = v
    payload_videos = merge_index_and_details(index_all, list(merged_map.values()))
    detail_count = sum(1 for v in payload_videos
                       if v.desc or v.tags or v.danmaku_texts)
    payload = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "accounts": account_info,
        "index_count": len(index_all),
        "detail_count": detail_count,
        "videos": [v.to_dict() for v in payload_videos],
    }
    (DATA / "videos.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"\n已保存：全量 {len(payload_videos)} 条视频（其中 {detail_count} 条含详情）"
          f" -> data/videos.json")


def load_existing() -> dict[str, VideoMeta]:
    """读取上次的 videos.json（保留已抓到的详情/弹幕，用于增量更新）。"""
    p = DATA / "videos.json"
    if not p.exists():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
        return {d["bvid"]: VideoMeta.from_dict(d)
                for d in payload.get("videos", [])}
    except Exception:
        return {}


def merge_index_and_details(index_all: list[dict],
                            details: list[VideoMeta]) -> list[VideoMeta]:
    """把「全量索引」和「抽样详情」合并成一份视频列表。

    索引里的每条视频都保留（用于统计术语覆盖度与时间），
    有详情的条目用详情对象替换（带回简介/标签/弹幕）。
    """
    by_bv = {v.bvid: v for v in details}
    merged: list[VideoMeta] = []
    seen: set[str] = set()
    for item in index_all:
        bv = item["bvid"]
        if bv in seen:
            continue
        seen.add(bv)
        v = by_bv.get(bv)
        if v is None:
            v = VideoMeta(
                bvid=bv,
                title=item.get("title", ""),
                pubdate=item.get("pubdate", 0),
                author=item.get("account", ""),
                mid=item.get("mid", 0),
            )
        v.collections = item.get("collections", [])
        if not v.author:
            v.author = item.get("account", "")
        if not v.pubdate:
            v.pubdate = item.get("pubdate", 0)
        merged.append(v)
    # 指定的、不在索引里的 BV
    for v in details:
        if v.bvid not in seen:
            merged.append(v)
    merged.sort(key=lambda x: x.pubdate, reverse=True)
    return merged



def cmd_enrich(args, cfg: dict) -> None:
    """为代表性视频补抓弹幕，供「语境原句」列使用。"""
    p = DATA / "videos.json"
    if not p.exists():
        raise SystemExit("! 还没有数据，请先运行：python main.py fetch")
    payload = json.loads(p.read_text(encoding="utf-8"))
    videos = [VideoMeta.from_dict(d) for d in payload["videos"]]
    by_bv = {v.bvid: v for v in videos}

    groups = cluster_videos(videos)
    # 已有人工释义/种子知识的词优先补原句
    ov_key = set()
    ov_path = DATA / "overrides.json"
    if ov_path.exists():
        try:
            ov = json.loads(ov_path.read_text(encoding="utf-8"))
            ov_key = {k for k, v in ov.items() if isinstance(v, dict)}
        except Exception:
            pass
    ordered = sorted(
        groups.items(),
        key=lambda kv: (0 if kv[1]["display"] in ov_key else 1,
                        -len(kv[1]["videos"]),
                        -max(v.pubdate for v in kv[1]["videos"])),
    )
    limit = (getattr(args, "limit", None) or getattr(args, "enrich_limit", None)
             or 200)
    todo: dict[str, VideoMeta] = {}
    for _, g in ordered[:limit]:
        vids = g["videos"]
        picks = {max(vids, key=lambda v: v.view or 0).bvid,
                 max(vids, key=lambda v: v.pubdate).bvid}
        for bv in picks:
            v = by_bv.get(bv)
            if v is not None and not v.danmaku_texts:
                todo[bv] = v

    client = get_client(cfg)
    items = list(todo.values())
    print(f"待抓弹幕：{len(items)} 条视频（覆盖前 {limit} 个热词）")
    t0 = time.time()
    ok = 0
    for i, v in enumerate(items, start=1):
        try:
            meta = client.video(v.bvid, with_danmaku=True)
        except BiliError as exc:
            print(f"  [{i}/{len(items)}] {v.bvid} 失败：{exc}")
            continue
        v.cid = meta.cid or v.cid
        v.view = v.view or meta.view
        v.danmaku_texts = meta.danmaku_texts or v.danmaku_texts
        if v.danmaku_texts:
            ok += 1
        if i % 10 == 0 or i == len(items):
            print(f"  [{i}/{len(items)}] {v.bvid} 弹幕 {len(v.danmaku_texts)} 条 "
                  f"({i / max(time.time() - t0, 1e-6):.1f} 条/秒)", flush=True)

    payload["videos"] = [v.to_dict() for v in videos]
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成：{ok}/{len(items)} 条视频拿到弹幕")


# --------------------------------------------------------------------------
def load_videos() -> list[VideoMeta]:
    p = DATA / "videos.json"
    if not p.exists():
        raise SystemExit("! 还没有数据，请先运行：python main.py fetch")
    payload = json.loads(p.read_text(encoding="utf-8"))
    return [VideoMeta.from_dict(d) for d in payload["videos"]]


def cmd_build(args, cfg: dict) -> None:
    videos = load_videos()
    accounts = json.loads((DATA / "accounts.json").read_text(encoding="utf-8")) \
        if (DATA / "accounts.json").exists() else []
    index = json.loads((DATA / "index.json").read_text(encoding="utf-8")) \
        if (DATA / "index.json").exists() else []

    print(f"载入 {len(videos)} 条视频，开始聚类…")
    groups = cluster_videos(videos)
    print(f"得到 {len(groups)} 个热词候选")

    llm_cfg = cfg.get("llm", {})
    api_key = args.api_key or llm_cfg.get("api_key") or ""
    use_llm = bool(api_key) and not args.no_llm

    if use_llm:
        print(f"使用大模型抽取：{llm_cfg.get('model')} @ {llm_cfg.get('base_url')}")
        ex = LLMExtractor(
            api_key=api_key,
            base_url=llm_cfg.get("base_url", "https://api.deepseek.com/v1"),
            model=llm_cfg.get("model", "deepseek-chat"),
            batch_size=int(llm_cfg.get("batch_size", 8)),
        )
        records = ex.extract(groups)
    else:
        print("未配置 API Key，使用规则兜底（释义字段留空，标注为低可信度）")
        records = rule_extract(groups)

    # 人工复核 / 种子知识回填
    ov_path = args.overrides or str(DATA / "overrides.json")
    records, hit = apply_overrides(records, ov_path)
    if hit:
        print(f"  已用 {ov_path} 回填/订正 {hit} 条")

    OUT.mkdir(parents=True, exist_ok=True)
    (DATA / "records.json").write_text(
        json.dumps([r.__dict__ for r in records], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    meta = {
        "生成时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "数据来源": "B站 UP主「梗指南」「梗百科」视频合集（公开接口）",
        "视频总数（索引）": len(index) or len(videos),
        "已抓详情": len(videos),
        "识别热词数": len(records),
        "抽取方式": "大模型" if use_llm else "规则兜底（未接大模型）",
        "模型": llm_cfg.get("model", "") if use_llm else "",
        "免责声明": "释义/年龄为推测值，请以代表视频为准自行复核；仅用于个人研究。",
    }

    xlsx = write_excel(records, videos, accounts, OUT / "meme_table.xlsx", meta)
    csv_p = write_csv(records, OUT / "meme_table.csv")
    md = write_markdown(records, OUT / "meme_table.md")
    print(f"\n✓ {xlsx}")
    print(f"✓ {csv_p}")
    print(f"✓ {md}")
    print(f"\n可信度分布：", end="")
    dist: dict[str, int] = {}
    for r in records:
        dist[r.confidence] = dist.get(r.confidence, 0) + 1
    print(dist)


# --------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="B站梗科普 UP 主热词汇总工具")
    ap.add_argument("--config", default="config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="抓取账号视频索引与详情")
    f.add_argument("--detail-limit", type=int, default=None,
                   help="抓取详情条数，0 表示全部；默认取 config")
    f.add_argument("--bvid-file", default=None, help="从文件读取 BV 列表")
    f.add_argument("--bvid", nargs="*", default=[], help="直接指定 BV 号")
    f.add_argument("--with-danmaku", action="store_true",
                   help="同时抓弹幕（更慢，但多了观众语料）")
    f.add_argument("--no-subtitle", action="store_true", help="不抓字幕")
    f.add_argument("--refresh", action="store_true",
                   help="忽略索引缓存，强制重新拉取（能发现新视频）")

    b = sub.add_parser("build", help="抽取并生成表格")
    b.add_argument("--no-llm", action="store_true", help="强制规则兜底")
    b.add_argument("--api-key", default=None, help="临时指定大模型 API Key")
    b.add_argument("--overrides", default=None, help="人工复核回填 JSON 路径")

    e = sub.add_parser("enrich", help="补抓弹幕，填充「语境原句」")
    e.add_argument("--limit", type=int, default=200, help="覆盖多少个热词")

    a = sub.add_parser("all", help="fetch + enrich + build")
    a.add_argument("--detail-limit", type=int, default=None)
    a.add_argument("--with-danmaku", action="store_true")
    a.add_argument("--enrich-limit", type=int, default=200)
    a.add_argument("--refresh", action="store_true")
    a.add_argument("--no-subtitle", action="store_true")
    a.add_argument("--no-llm", action="store_true")
    a.add_argument("--api-key", default=None)
    a.add_argument("--overrides", default=None)

    args = ap.parse_args()
    cfg = load_config(ROOT / args.config)

    if args.cmd == "fetch":
        cmd_fetch(args, cfg)
    elif args.cmd == "build":
        cmd_build(args, cfg)
    elif args.cmd == "enrich":
        cmd_enrich(args, cfg)
    elif args.cmd == "all":
        cmd_fetch(args, cfg)
        cmd_enrich(args, cfg)
        cmd_build(args, cfg)


if __name__ == "__main__":
    main()
