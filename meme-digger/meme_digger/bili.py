"""B 站数据采集模块（免登录优先，可选 Cookie 增强）。

提供的数据链路（按可靠性排序）：
1. 合集接口  seasons_series_list -> seasons_archives_list   免登录，可拿全量 BV
2. 视频详情  web-interface/view + view/detail(Tags)          免登录
3. 弹幕     comment.bilibili.com/{cid}.xml                   免登录
4. 字幕     player/v2 (subtitles)                            需登录 Cookie
5. 空间列表 space/wbi/arc/search                             需登录 Cookie（风控较严）
"""
from __future__ import annotations

import json
import random
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Iterable

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


class BiliError(RuntimeError):
    pass


@dataclass
class VideoMeta:
    """一条视频的元数据。"""

    bvid: str
    title: str
    pubdate: int
    mid: int = 0
    author: str = ""
    desc: str = ""
    tags: list[str] = field(default_factory=list)
    duration: int = 0
    cid: int = 0
    aid: int = 0
    view: int = 0
    like: int = 0
    danmaku: int = 0
    danmaku_texts: list[str] = field(default_factory=list)
    subtitle_text: str = ""
    collections: list[str] = field(default_factory=list)
    source: str = ""

    @property
    def url(self) -> str:
        return f"https://www.bilibili.com/video/{self.bvid}"

    @property
    def date_str(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.pubdate))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["url"] = self.url
        d["date"] = self.date_str
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "VideoMeta":
        keys = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in keys})


class BiliClient:
    def __init__(
        self,
        cookie: str = "",
        delay: float = 0.7,
        cache_dir: str | Path = "data/cache",
        timeout: int = 20,
    ) -> None:
        self.delay = delay
        self.timeout = timeout
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.s = requests.Session()
        self.s.headers.update(
            {
                "User-Agent": UA,
                "Referer": "https://www.bilibili.com/",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )
        if cookie:
            self.s.headers["Cookie"] = cookie
        self._bootstrapped = False

    # ---------------- 基础设施 ----------------
    def bootstrap(self) -> None:
        """拿 buvid3/buvid4，降低被 412 的概率。"""
        if self._bootstrapped:
            return
        try:
            self.s.get("https://www.bilibili.com/", timeout=self.timeout)
            spi = self.s.get(
                "https://api.bilibili.com/x/frontend/finger/spi", timeout=self.timeout
            ).json()
            data = spi.get("data") or {}
            for name, key in (("buvid3", "b_3"), ("buvid4", "b_4")):
                if data.get(key):
                    self.s.cookies.set(name, data[key], domain=".bilibili.com")
        except Exception:
            pass
        self._bootstrapped = True

    def _sleep(self) -> None:
        time.sleep(self.delay + random.uniform(0, self.delay * 0.6))

    def _get(self, url: str, params: dict | None = None, retries: int = 3,
             headers: dict | None = None) -> dict:
        self.bootstrap()
        last: Exception | None = None
        for attempt in range(retries):
            try:
                self._sleep()
                r = self.s.get(
                    url, params=params, timeout=self.timeout, headers=headers
                )
                if r.status_code == 412:
                    raise BiliError("HTTP 412 被风控，请降低频率或配置 Cookie")
                if r.status_code != 200:
                    raise BiliError(f"HTTP {r.status_code}")
                payload = r.json()
                code = payload.get("code")
                if code == 0:
                    return payload.get("data") or {}
                if code in (-352, -412, -401):
                    raise BiliError(f"接口风控 code={code}: {payload.get('message')}")
                raise BiliError(f"接口返回 code={code}: {payload.get('message')}")
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < retries - 1:
                    time.sleep(2.0 * (attempt + 1))
        raise BiliError(f"请求失败 {url}: {last}")

    # ---------------- 缓存 ----------------
    def _cache_path(self, name: str) -> Path:
        return self.cache_dir / f"{name}.json"

    def _cache_read(self, name: str) -> Any | None:
        p = self._cache_path(name)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def clear_cache(self, prefixes: list[str] | None = None) -> int:
        """删除缓存文件（按前缀），返回删除数量。用于强制刷新索引。"""
        n = 0
        for f in self.cache_dir.glob("*.json"):
            if not prefixes or any(f.name.startswith(p) for p in prefixes):
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        return n

    def _cache_write(self, name: str, obj: Any) -> None:
        self._cache_path(name).write_text(
            json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    # ---------------- 账号 ----------------
    def user_card(self, mid: int) -> dict:
        name = f"card_{mid}"
        cached = self._cache_read(name)
        if cached:
            return cached
        data = self._get("https://api.bilibili.com/x/web-interface/card", {"mid": mid})
        card = data.get("card") or {}
        follower = data.get("follower")
        if isinstance(follower, dict):
            fans = follower.get("fans", 0)
        elif isinstance(follower, int):
            fans = follower
        else:
            fans = card.get("fans", 0) or 0
        info = {
            "mid": mid,
            "name": card.get("name", ""),
            "sign": card.get("sign", ""),
            "fans": fans,
            "level": (card.get("level_info") or {}).get("current_level", 0),
            "archive_count": (data.get("archive_count") or 0),
        }
        self._cache_write(name, info)
        return info

    # ---------------- 合集 -> 全量 BV ----------------
    def collections(self, mid: int) -> list[dict]:
        """返回该 UP 的全部合集/系列（含 season_id 与 total）。"""
        name = f"collections_{mid}"
        cached = self._cache_read(name)
        if cached:
            return cached
        out: list[dict] = []
        page = 1
        while page <= 10:
            data = self._get(
                "https://api.bilibili.com/x/polymer/web-space/seasons_series_list",
                {"mid": mid, "page_num": page, "page_size": 20},
                headers={
                    "Referer": f"https://space.bilibili.com/{mid}/channel/series"
                },
            )
            items = data.get("items_lists") or {}
            seasons = items.get("seasons_list") or []
            series = items.get("series_list") or []
            if not seasons and not series:
                break
            for s in seasons:
                meta = s.get("meta") or {}
                out.append(
                    {
                        "kind": "season",
                        "id": meta.get("season_id"),
                        "name": meta.get("name", ""),
                        "total": meta.get("total", 0),
                    }
                )
            for s in series:
                meta = s.get("meta") or {}
                out.append(
                    {
                        "kind": "series",
                        "id": meta.get("series_id"),
                        "name": meta.get("name", ""),
                        "total": meta.get("total", 0),
                    }
                )
            total_pages = (items.get("page") or {}).get("total", 1)
            if page >= total_pages:
                break
            page += 1
        self._cache_write(name, out)
        return out

    def collection_archives(
        self, mid: int, collection: dict, page_size: int = 30
    ) -> list[dict]:
        """分页拉取某个合集/系列下的全部视频条目（bvid/title/pubdate）。"""
        cid_ = collection["id"]
        kind = collection["kind"]
        name = f"archives_{kind}_{cid_}"
        cached = self._cache_read(name)
        if cached:
            return cached
        if kind == "season":
            url = "https://api.bilibili.com/x/polymer/web-space/seasons_archives_list"
            params = {"mid": mid, "season_id": cid_, "page_size": page_size}
        else:
            url = "https://api.bilibili.com/x/series/archives"
            params = {"mid": mid, "series_id": cid_, "page_size": page_size}

        out: list[dict] = []
        page = 1
        total = None
        while True:
            p = dict(params, page_num=page)
            data = self._get(url, p, headers={"Referer": f"https://space.bilibili.com/{mid}"})
            archives = data.get("archives") or []
            if not archives:
                break
            for a in archives:
                out.append(
                    {
                        "bvid": a.get("bvid") or a.get("bvid", ""),
                        "title": a.get("title", ""),
                        "pubdate": a.get("pubdate") or a.get("ctime") or 0,
                    }
                )
            total = (data.get("page") or {}).get("total", total)
            if total is not None and len(out) >= total:
                break
            # 注意：接口偶尔返回「短页」（30 条里少 1 条，是失效视频），
            # 不能据此判断到底，只以 total 和空页为准。
            page += 1
            if page > 200:  # 安全阀
                break
        self._cache_write(name, out)
        return out

    def all_videos(self, mid: int) -> list[dict]:
        """汇总该 UP 所有合集中的视频（按 bvid 去重，保留合集归属）。"""
        name = f"allvideos_{mid}"
        cached = self._cache_read(name)
        if cached:
            return cached
        seen: dict[str, dict] = {}
        # 1) 空间投稿：完整性最好，无合集的号只能靠它
        try:
            for v in self.space_videos(mid):
                if not v["bvid"]:
                    continue
                seen[v["bvid"]] = {
                    "bvid": v["bvid"], "title": v["title"],
                    "pubdate": v["pubdate"], "collections": [],
                }
            print(f"  空间接口拿到 {len(seen)} 条投稿")
        except BiliError as exc:
            print(f"  空间接口不可用（{exc}），改用合集")
        # 2) 合集：补充归属，也补齐空间接口漏掉的
        for col in self.collections(mid):
            try:
                arcs = self.collection_archives(mid, col)
            except BiliError:
                continue
            for a in arcs:
                item = seen.setdefault(
                    a["bvid"],
                    {"bvid": a["bvid"], "title": a["title"],
                     "pubdate": a["pubdate"], "collections": []},
                )
                if col["name"] not in item["collections"]:
                    item["collections"].append(col["name"])
        result = sorted(seen.values(), key=lambda x: x["pubdate"], reverse=True)
        self._cache_write(name, result)
        return result


    # ---------------- wbi 签名 ----------------
    def _ensure_fingerprint(self) -> None:
        """补齐 _uuid / b_lsid，空间接口风控校验会看这些。"""
        if getattr(self, "_fp_done", False):
            return
        import uuid as _uuid
        self.bootstrap()
        try:
            self.s.cookies.set(
                "_uuid", str(_uuid.uuid4()).upper() + "infoc", domain=".bilibili.com")
            self.s.cookies.set(
                "b_lsid",
                "".join(random.choices("0123456789ABCDEF", k=8))
                + "_" + str(int(time.time() * 1000)),
                domain=".bilibili.com")
        except Exception:
            pass
        self._fp_done = True

    def _wbi_key(self) -> str:
        if getattr(self, "_wbi_cached", ""):
            return self._wbi_cached
        self.bootstrap()
        nav = self.s.get(
            "https://api.bilibili.com/x/web-interface/nav", timeout=self.timeout
        ).json()
        wbi = (nav.get("data") or {}).get("wbi_img") or {}
        img = wbi.get("img_url", "").rsplit("/", 1)[-1].split(".")[0]
        sub = wbi.get("sub_url", "").rsplit("/", 1)[-1].split(".")[0]
        raw = img + sub
        if len(raw) < 64:
            raise BiliError("拿不到 wbi 密钥")
        self._wbi_cached = "".join(raw[i] for i in MIXIN_KEY_ENC_TAB)[:32]
        return self._wbi_cached

    def _sign(self, params: dict) -> dict:
        import hashlib
        import urllib.parse
        p = dict(params)
        p["wts"] = int(time.time())
        q = urllib.parse.urlencode(sorted(p.items()))
        p["w_rid"] = hashlib.md5((q + self._wbi_key()).encode()).hexdigest()
        return p

    # ---------------- 空间投稿（无合集时兜底） ----------------
    def _fresh_get(self, url: str, params: dict, headers: dict | None = None,
                   timeout: int | None = None) -> dict:
        """用一条全新连接发请求，并拷入当前 Cookie。

        空间接口会按连接给风控标记，主会话复用连接时容易一直 412；
        每次新建 Session 可稳定绕过。
        """
        s = requests.Session()
        s.headers.update({
            "User-Agent": self.s.headers.get("User-Agent", UA),
            "Referer": "https://www.bilibili.com/",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        for ck in self.s.cookies:
            try:
                s.cookies.set(ck.name, ck.value, domain=ck.domain, path=ck.path)
            except Exception:
                pass
        try:
            r = s.get(url, params=params, headers=headers,
                      timeout=timeout or self.timeout)
            if r.status_code == 412:
                raise BiliError("HTTP 412 被风控")
            if r.status_code != 200:
                raise BiliError(f"HTTP {r.status_code}")
            payload = r.json()
            if payload.get("code") != 0:
                raise BiliError(
                    f"接口返回 code={payload.get('code')}: {payload.get('message')}")
            return payload.get("data") or {}
        finally:
            s.close()

    def space_videos(self, mid: int, page_size: int = 50) -> list[dict]:
        """UP 主全部投稿。需要 wbi 签名 + 指纹 Cookie，且要用干净连接。"""
        name = f"space_{mid}"
        cached = self._cache_read(name)
        if cached is not None:
            return cached
        self._ensure_fingerprint()
        self._wbi_key()
        out: list[dict] = []
        page = 1
        while page <= 100:
            p = self._sign({
                "mid": mid, "ps": page_size, "pn": page, "order": "pubdate",
                "platform": "web", "web_location": 1550101,
                "dm_img_list": "[]",
                "dm_img_str": "V2ViR0wgMS4wIChPcGVuR0wgRVMgMi4wIENocm9taXVtKQ",
                "dm_cover_img_str": "QU5HTEUgKE5WSURJQSwgTlZJRElBIEdlRm9yY2UgR1RYIDE2NTAgKDB4MDAwMDFGOTEpIERpcmVjdDNEMTEgdnNfNV8wIHBzXzVfMCwgRDNEMTEpR29vZ2xlIEluYy4gKE5WSURJQS",
                "dm_img_inter": '{"ds":[],"wh":[0,0,0],"of":[0,0,0]}',
            })
            data = None
            for attempt in range(5):
                try:
                    data = self._fresh_get(
                        "https://api.bilibili.com/x/space/wbi/arc/search", p,
                        headers={"Referer": f"https://space.bilibili.com/{mid}/video"})
                    break
                except BiliError as exc:
                    if attempt == 4:
                        if page == 1:
                            raise
                        print(f"  ! 第 {page} 页重试 5 次仍失败（{exc}），提前结束")
                        break
                    wait = 3 * (attempt + 1) + random.uniform(0, 2)
                    time.sleep(wait)
            if data is None:
                break
            vlist = ((data.get("list") or {}).get("vlist")) or []
            if not vlist:
                break
            for v in vlist:
                out.append({
                    "bvid": v.get("bvid", ""),
                    "title": v.get("title", ""),
                    "pubdate": v.get("created", 0) or v.get("pubdate", 0),
                })
            total = (data.get("page") or {}).get("count")
            if total and len(out) >= int(total):
                break
            page += 1
            time.sleep(max(self.delay, 2.0) + random.uniform(0, 1.5))
        if not out:
            raise BiliError("空间接口没有返回视频")
        self._cache_write(name, out)
        return out

    # ---------------- 视频详情 ----------------
    def video(self, bvid: str, with_danmaku: bool = False,
              with_subtitle: bool = False) -> VideoMeta:
        cache_name = f"video_{bvid}"
        cached = self._cache_read(cache_name)
        if cached:
            meta = VideoMeta.from_dict(cached)
            need_dm = with_danmaku and not meta.danmaku_texts
            need_sub = with_subtitle and not meta.subtitle_text
            if not need_dm and not need_sub:
                return meta
        else:
            # view/detail 一次请求同时返回 View 与 Tags，比分开请求省一半流量
            data = self._get(
                "https://api.bilibili.com/x/web-interface/view/detail", {"bvid": bvid}
            )
            view = data.get("View") or data
            owner = view.get("owner") or {}
            stat = view.get("stat") or {}
            tags = [t.get("tag_name", "") for t in (data.get("Tags") or [])]
            meta = VideoMeta(
                bvid=view.get("bvid", bvid),
                title=view.get("title", ""),
                pubdate=view.get("pubdate", 0),
                mid=owner.get("mid", 0),
                author=owner.get("name", ""),
                desc=view.get("desc", "") or "",
                tags=[t for t in tags if t],
                duration=view.get("duration", 0),
                cid=view.get("cid", 0),
                aid=view.get("aid", 0),
                view=stat.get("view", 0),
                like=stat.get("like", 0),
                danmaku=stat.get("danmaku", 0),
            )

        if with_danmaku and not meta.danmaku_texts and meta.cid:
            try:
                meta.danmaku_texts = self.danmaku(meta.cid)
            except Exception:
                meta.danmaku_texts = []

        if with_subtitle and not meta.subtitle_text:
            try:
                meta.subtitle_text = self.subtitles(meta.bvid, meta.cid)
            except Exception:
                meta.subtitle_text = ""

        self._cache_write(cache_name, meta.to_dict())
        return meta

    def tags(self, bvid: str, aid: int) -> list[str]:
        name = f"tags_{bvid}"
        cached = self._cache_read(name)
        if cached is not None:
            return cached
        try:
            data = self._get(
                "https://api.bilibili.com/x/web-interface/view/detail", {"bvid": bvid}
            )
            tags = [t.get("tag_name", "") for t in (data.get("Tags") or [])]
            tags = [t for t in tags if t]
        except Exception:
            tags = []
        self._cache_write(name, tags)
        return tags

    def danmaku(self, cid: int, limit: int = 600) -> list[str]:
        """弹幕 XML，免登录。作为“观众真实反应/语境”的语料。"""
        if not cid:
            return []
        name = f"dm_{cid}"
        cached = self._cache_read(name)
        if cached is not None:
            return cached[:limit]
        self._sleep()
        try:
            r = self.s.get(
                f"https://comment.bilibili.com/{cid}.xml", timeout=self.timeout
            )
            r.raise_for_status()
            root = ET.fromstring(r.content)
            texts = []
            for d in root.findall("d"):
                if d.text:
                    texts.append(d.text.strip())
                if len(texts) >= limit:
                    break
            self._cache_write(name, texts)
            return texts
        except Exception:
            return []

    def subtitles(self, bvid: str, cid: int) -> str:
        """字幕需要登录 Cookie；无字幕或未登录时返回空串。"""
        try:
            data = self._get(
                "https://api.bilibili.com/x/player/v2",
                {"bvid": bvid, "cid": cid},
            )
        except BiliError:
            return ""
        subs = ((data.get("subtitle") or {}).get("subtitles")) or []
        if not subs:
            return ""
        # 优先中文
        subs.sort(key=lambda x: 0 if str(x.get("lan", "")).startswith("zh") else 1)
        url = subs[0].get("subtitle_url", "")
        if url.startswith("//"):
            url = "https:" + url
        if not url:
            return ""
        try:
            self._sleep()
            r = self.s.get(url, timeout=self.timeout)
            body = r.json().get("body") or []
            return "\n".join(x.get("content", "") for x in body)
        except Exception:
            return ""


def merge_collection_membership(videos: Iterable[VideoMeta],
                                index: list[dict]) -> list[VideoMeta]:
    """把抓取到的合集归属回填到 VideoMeta 上。"""
    by_bv = {v.bvid: v for v in videos}
    for item in index:
        v = by_bv.get(item["bvid"])
        if v is not None:
            v.collections = item.get("collections", [])
            if not v.pubdate:
                v.pubdate = item.get("pubdate", 0)
    return list(by_bv.values())


def parse_bvid_list(text: str) -> list[str]:
    """从任意文本里提取 BV 号。"""
    return list(dict.fromkeys(re.findall(r"BV[0-9A-Za-z]{10}", text)))
