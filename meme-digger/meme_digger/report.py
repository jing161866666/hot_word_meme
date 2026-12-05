"""输出 Excel 表格 / CSV / Markdown。"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .bili import VideoMeta
from .extract import HEADERS, MemeRecord

HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)

CONF_FILL = {
    "高": PatternFill("solid", fgColor="C6EFCE"),
    "中": PatternFill("solid", fgColor="FFEB9C"),
    "低": PatternFill("solid", fgColor="FFC7CE"),
}

WIDTHS = [17, 38, 40, 34, 14, 27, 22, 14, 10, 10, 12, 12, 14, 34, 11, 14, 30, 24]


def _style_header(ws, ncols: int, row: int = 1) -> None:
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = HDR_FILL
        cell.font = HDR_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    ws.row_dimensions[row].height = 40


def _set_widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _records_sheet(wb, title: str, records: list[MemeRecord], first: bool = False):
    """写一张热词表（表头 + 数据 + 样式 + 筛选 + 冻结）。"""
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(HEADERS)
    _style_header(ws, len(HEADERS))
    for rec in records:
        ws.append(rec.to_row())

    for r in range(2, ws.max_row + 1):
        for c in range(1, len(HEADERS) + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = BORDER
            cell.alignment = WRAP
        for c in (5, 8, 9, 10, 11, 12, 13, 15, 16):
            ws.cell(row=r, column=c).alignment = CENTER
        conf = str(ws.cell(row=r, column=9).value or "")
        for k, fill in CONF_FILL.items():
            if conf.startswith(k):
                ws.cell(row=r, column=9).fill = fill
                break
        bv = str(ws.cell(row=r, column=13).value or "")
        if bv.startswith("BV"):
            cell = ws.cell(row=r, column=13)
            cell.hyperlink = f"https://www.bilibili.com/video/{bv}"
            cell.font = Font(color="0563C1", underline="single")

    _set_widths(ws, WIDTHS)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{ws.max_row}"
    return ws


def write_excel(
    records: list[MemeRecord],
    videos: list[VideoMeta],
    accounts: list[dict],
    path: str | Path,
    meta: dict | None = None,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    # ---------------- Sheet 1 热词总表 ----------------
    _records_sheet(wb, "热词总表", records, first=True)

    # ---------------- Sheet 1b 已释义热词 ----------------
    filled = [r for r in records if (r.definition or "").strip()]
    filled.sort(key=lambda r: (-r.video_count, r.first_date))
    if filled:
        _records_sheet(wb, "已释义热词", filled)

    # ---------------- Sheet 2 视频索引 ----------------
    ws2 = wb.create_sheet("视频索引")
    h2 = ["序号", "BV号", "标题", "发布日期", "播放量", "弹幕数", "UP主",
          "所属合集", "解析状态", "链接"]
    ws2.append(h2)
    _style_header(ws2, len(h2))
    parsed = {v.bvid for v in videos if v.desc or v.danmaku_texts or v.subtitle_text}
    for i, v in enumerate(videos, start=1):
        ws2.append([
            i, v.bvid, v.title, v.date_str, v.view, v.danmaku, v.author,
            " / ".join(v.collections), "有详情" if v.bvid in parsed else "仅索引",
            v.url,
        ])
    for r in range(2, ws2.max_row + 1):
        for c in range(1, len(h2) + 1):
            cell = ws2.cell(row=r, column=c)
            cell.border = BORDER
            cell.alignment = WRAP if c in (3, 8) else CENTER
        cell = ws2.cell(row=r, column=2)
        cell.hyperlink = ws2.cell(row=r, column=10).value
        cell.font = Font(color="0563C1", underline="single")
    _set_widths(ws2, [6, 15, 46, 12, 10, 9, 14, 22, 10, 42])
    ws2.freeze_panes = "C2"
    ws2.auto_filter.ref = f"A1:J{ws2.max_row}"

    # ---------------- Sheet 3 账号 ----------------
    ws3 = wb.create_sheet("账号信息")
    h3 = ["UP主", "UID", "粉丝数", "签名", "主页", "收录视频数", "热词数"]
    ws3.append(h3)
    _style_header(ws3, len(h3))
    for a in accounts:
        mine = [r for r in records if a["name"] in r.accounts]
        ws3.append([
            a.get("name", ""), a.get("mid", ""), a.get("fans", 0),
            a.get("sign", ""), f"https://space.bilibili.com/{a.get('mid','')}",
            a.get("collected", 0), len(mine),
        ])
    for r in range(2, ws3.max_row + 1):
        for c in range(1, len(h3) + 1):
            cell = ws3.cell(row=r, column=c)
            cell.border = BORDER
            cell.alignment = WRAP if c == 4 else CENTER
        cell = ws3.cell(row=r, column=5)
        cell.hyperlink = cell.value
        cell.font = Font(color="0563C1", underline="single")
    # 数字列格式化
    for r in range(2, ws3.max_row + 1):
        for c in (3, 6, 7):
            ws3.cell(row=r, column=c).number_format = "#,##0"
    _set_widths(ws3, [16, 14, 12, 40, 40, 12, 10])

    # ---------------- Sheet 4 字段说明 ----------------
    ws4 = wb.create_sheet("字段说明")
    ws4.append(["字段", "含义与生成方式"])
    _style_header(ws4, 2)
    notes = [
        ("热词", "从视频标题按模板「XXX是什么梗【梗指南】」解析得到的梗名"),
        ("释义", "大模型依据标题/简介/标签/弹幕 + 自身知识生成的一句话解释；可由人工覆盖"),
        ("上下文", "该梗在什么场合、什么语气下使用（原「使用语境/示例」列）"),
        ("语境原句", "从弹幕/视频简介里抓到的、真正含这个梗的原句，标注来源；抓不到则留空"),
        ("主要受众年龄", "推断值：梗的主要使用人群年龄段，非官方数据，仅作参考"),
        ("流行时间", "多来源：①各账号收录该梗的日期区间（脚本自动计算）②大模型对起势/出圈时间的估计"),
        ("出处/来源", "梗的原始出处（人物/事件/作品）"),
        ("主要平台", "该梗主要传播的平台组合"),
        ("可信度", "高=多视频+资料充分；中=单视频或资料有限；低=仅标题规则、未接大模型"),
        ("收录视频数", "两个账号中共有多少条视频讲了该梗"),
        ("最早收录 / 最近收录", "脚本按发布日期自动计算，可作为「流行时间」的硬证据"),
        ("代表视频BV / 标题 / 播放量", "该梗播放量最高的一条视频"),
        ("证据链接", "可直接点开的视频地址，便于人工复核"),
    ]
    for k, v in notes:
        ws4.append([k, v])
    for r in range(2, ws4.max_row + 1):
        for c in (1, 2):
            cell = ws4.cell(row=r, column=c)
            cell.border = BORDER
            cell.alignment = WRAP
    _set_widths(ws4, [22, 90])

    if meta:
        ws5 = wb.create_sheet("运行信息")
        ws5.append(["项目", "值"])
        _style_header(ws5, 2)
        for k, v in meta.items():
            ws5.append([k, v])
        for r in range(2, ws5.max_row + 1):
            for c in (1, 2):
                ws5.cell(row=r, column=c).border = BORDER
                ws5.cell(row=r, column=c).alignment = WRAP
        _set_widths(ws5, [24, 90])

    try:
        wb.save(path)
    except PermissionError:
        # 文件正被 Excel 打开时会锁住，改存带时间戳的副本
        alt = path.with_name(f"{path.stem}_latest{path.suffix}")
        wb.save(alt)
        print(f"  ! {path.name} 被占用（多半已在 Excel 打开），已改存为 {alt.name}；关闭 Excel 后可重跑覆盖")
        return alt
    return path


def write_csv(records: list[MemeRecord], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig 保证 Excel 双击打开不乱码
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADERS)
        for rec in records:
            w.writerow(rec.to_row())
    return path


def write_markdown(records: list[MemeRecord], path: str | Path,
                   top_n: int = 40) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 已释义的排前面，方便直接阅读
    ordered = sorted(
        records, key=lambda r: (0 if r.definition else 1, -r.video_count, r.first_date)
    )
    lines = [
        "# B站「梗指南 / 梗百科」热词释义表",
        "",
        f"共 {len(records)} 个热词，按收录视频数排序展示前 {min(top_n, len(ordered))} 条。",
        "",
        "| 热词 | 释义 | 语境 | 受众年龄 | 流行时间 | 收录数 | 代表视频 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in ordered[:top_n]:
        def esc(s: str) -> str:
            return (s or "").replace("|", "\\|").replace("\n", " ")

        lines.append(
            f"| {esc(r.term)} | {esc(r.definition) or '—'} | {esc(r.context) or '—'} "
            f"| {esc(r.age_group) or '—'} | {esc(r.popularity) or '—'} | {r.video_count} "
            f"| [{r.top_bvid}](https://www.bilibili.com/video/{r.top_bvid}) |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
