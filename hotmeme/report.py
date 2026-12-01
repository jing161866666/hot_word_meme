from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .analyze import parse_week
from .collect import PLATFORM_NAMES
from .config import Config
from .store import Store

from .text import canonical

log = logging.getLogger(__name__)

TITLE_FONT = Font(name="微软雅黑", size=18, bold=True, color="1F4E79")
SUBTITLE_FONT = Font(name="微软雅黑", size=10, color="808080")
HEADER_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
BODY_FONT = Font(name="微软雅黑", size=10)
LINK_FONT = Font(name="微软雅黑", size=10, color="0563C1", underline="single")
ZEBRA_FILL = PatternFill("solid", fgColor="F2F7FB")
THIN = Side(style="thin", color="D9E1F2")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)


def _display_width(text: Any) -> int:
    s = str(text or "")
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _write_header(ws: Worksheet, row: int, headers: list[str]) -> None:
    ws.row_dimensions[row].height = 28
    for col, name in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = BORDER


def _fit_columns(ws: Worksheet, widths: list[int]) -> None:
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width


def _style_body(ws: Worksheet, first_row: int, last_row: int, cols: int) -> None:
    for row in range(first_row, last_row + 1):
        for col in range(1, cols + 1):
            cell = ws.cell(row=row, column=col)
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = LEFT
            if (row - first_row) % 2 == 1:
                cell.fill = ZEBRA_FILL


def _decode_list(raw: str) -> list:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (ValueError, TypeError):
        return []


def _candidate_type(row: Any) -> str:
    try:
        if "is_fallback" in row.keys() and row["is_fallback"]:
            return "高频热词"
    except (AttributeError, IndexError):
        pass
    novelty = float(row["novelty"] or 0)
    burst = float(row["burst"] or 0)
    platforms = int(row["platform_count"] or 0)
    if novelty >= 0.66 and burst >= 2:
        return "新词候选"
    if novelty >= 0.66:
        return "新词"
    if burst >= 2:
        return "热度突增"
    if platforms >= 3:
        return "跨平台扩散"
    return "高频热词"


def _overview(
    ws: Worksheet,
    week: str,
    candidates: list[Any],
    examples: list[Any],
    items: int,
    title: str,
    mode: str = "weekly",
) -> None:
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:H1")
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 34

    status = {"daily": "每日更新中", "review": "审核预览（未覆盖正式表）"}.get(mode, "周度汇总")
    ws.merge_cells("A2:H2")
    ws["A2"] = (
        f"周期：{week}  |  更新：{datetime.now():%Y-%m-%d %H:%M}  |  "
        f"内容 {items} 条  |  热梗 {len(candidates)} 个  |  用例 {len(examples)} 条  |  {status}"
    )
    ws["A2"].font = SUBTITLE_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 20

    ws.merge_cells("A3:H3")
    if mode == "daily":
        note = "本周进行中：每天 08:00 采集后刷新候选热词，每个候选补 5 条用例并用 HanLP 标注情感；每周一 08:20 汇总为 10–20 条用例。"
    elif mode == "review":
        note = "审核预览：重跑分词与候选筛选，未覆盖正式周报；确认后再生成正式表。"
    else:
        note = "本表为周度汇总，每条候选热梗 10–20 条用例，情感极性由 HanLP 标注。"
    ws["A3"] = note
    ws["A3"].font = SUBTITLE_FONT
    ws["A3"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[3].height = 18

    headers = ["排名", "热梗", "综合得分", "出现次数", "覆盖内容", "平台数", "用例数", "类型"]
    _write_header(ws, 4, headers)
    for idx, row in enumerate(candidates[:10], start=1):
        r = 4 + idx
        values = [
            idx,
            row["term"],
            round(float(row["score"] or 0), 4),
            int(row["freq"] or 0),
            int(row["doc_freq"] or 0),
            int(row["platform_count"] or 0),
            int(row["example_count"] or 0),
            _candidate_type(row),
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=col, value=value)
            cell.alignment = CENTER if col != 2 else LEFT

    start = 5
    end = 4 + max(1, len(candidates[:10]))
    _style_body(ws, start, end, len(headers))
    for r in range(start, end + 1):
        ws.cell(row=r, column=2).font = Font(name="微软雅黑", size=10, bold=True)
    _fit_columns(ws, [6, 22, 10, 10, 10, 8, 8, 12])

    note_row = end + 2
    ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=8)
    ws.cell(row=note_row, column=1, value=(
        "说明：综合得分 = 词频 33% + 跨平台覆盖 20% + 新词度 16% + 热度增幅 10% + 梗特征 13% + 词典未登录词 8%。"
        "新词度基于过去数周基线计算；首次运行时基线为空，新词度会偏高，建议连续运行 2 周后使用。"
    )).font = SUBTITLE_FONT
    ws.cell(row=note_row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[note_row].height = 62


def _candidates_sheet(
    ws: Worksheet,
    rows: list[Any],
    context_map: dict[str, str] | None = None,
    novelty_weight: float = 0.25,
) -> None:
    context_map = context_map or {}
    headers = ["抓取时间", "排名", "热梗", "综合得分", "出现次数", "覆盖内容", "平台数", "覆盖平台",
               "新词度", "新词度加权分", "热度增幅", "凝聚度", "用例数", "类型", "示例标题", "抓取上下文"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        platforms = "、".join(PLATFORM_NAMES.get(p, p) for p in _decode_list(row["platforms"]))
        titles = _decode_list(row["sample_titles"])
        snapshot = str(row["snapshot_at"] or "")[:16] if "snapshot_at" in row.keys() else ""
        novelty = float(row["novelty"] or 0)
        values = [
            snapshot,
            idx,
            row["term"],
            round(float(row["score"] or 0), 4),
            int(row["freq"] or 0),
            int(row["doc_freq"] or 0),
            int(row["platform_count"] or 0),
            platforms,
            round(novelty, 2),
            round(novelty * novelty_weight, 4),
            round(float(row["burst"] or 0), 2),
            round(float(row["cohesion"] or 0), 2),
            int(row["example_count"] or 0),
            _candidate_type(row),
            " / ".join(titles[:3]),
            context_map.get(row["term"], ""),
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = LEFT if col in (8, 15, 16) else CENTER
    _style_body(ws, 2, len(rows) + 1, len(headers))
    for r in range(2, len(rows) + 2):
        ws.cell(row=r, column=3).font = Font(name="微软雅黑", size=10, bold=True)
        ws.row_dimensions[r].height = 36
    _fit_columns(ws, [16, 6, 20, 11, 10, 10, 9, 14, 9, 12, 10, 9, 9, 12, 38, 52])
    ws.freeze_panes = "D2"
    if rows:
        ws.auto_filter.ref = f"A1:P{len(rows) + 1}"
        ws.conditional_formatting.add(
            f"D2:D{len(rows) + 1}",
            ColorScaleRule(start_type="min", start_color="FFF2CC", mid_type="percentile", mid_value=50,
                           mid_color="FFD966", end_type="max", end_color="F4B183"),
        )


def _history_sheet(ws: Worksheet, rows: list[Any]) -> None:
    headers = ["日期", "热梗", "综合得分", "词频", "覆盖内容", "平台数", "覆盖平台", "示例标题"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        platforms = "、".join(PLATFORM_NAMES.get(p, p) for p in _decode_list(row["platforms"]))
        titles = _decode_list(row["sample_titles"])
        values = [
            row["run_date"],
            row["term"],
            round(float(row["score"] or 0), 4),
            int(row["freq"] or 0),
            int(row["doc_freq"] or 0),
            int(row["platform_count"] or 0),
            platforms,
            " / ".join(titles[:2]),
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = LEFT if col in (7, 8) else CENTER
    _style_body(ws, 2, len(rows) + 1, len(headers))
    for r in range(2, len(rows) + 2):
        ws.cell(row=r, column=2).font = Font(name="微软雅黑", size=10, bold=True)
    _fit_columns(ws, [12, 18, 10, 8, 9, 8, 16, 52])
    ws.freeze_panes = "C2"
    if rows:
        ws.auto_filter.ref = f"A1:H{len(rows) + 1}"


def _contexts_sheet(ws: Worksheet, rows: list[dict[str, Any]]) -> None:
    headers = ["序号", "热梗", "平台", "日期", "标题", "上下文", "链接"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        values = [
            idx,
            row["term"],
            PLATFORM_NAMES.get(row["platform"], row["platform"]),
            row["date"],
            row["title"],
            row["context"],
            row["url"],
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = CENTER if col in (1, 3, 4) else LEFT
        link_cell = ws.cell(row=idx + 1, column=7)
        if row["url"]:
            link_cell.hyperlink = row["url"]
            link_cell.font = LINK_FONT
        ws.row_dimensions[idx + 1].height = 42
    _style_body(ws, 2, len(rows) + 1, len(headers))
    for r in range(2, len(rows) + 2):
        cell = ws.cell(row=r, column=7)
        if cell.hyperlink:
            cell.font = LINK_FONT
    _fit_columns(ws, [6, 16, 8, 12, 40, 52, 42])
    ws.freeze_panes = "C2"
    if rows:
        ws.auto_filter.ref = f"A1:G{len(rows) + 1}"


def _sentiment_label(value: Any) -> str:
    if value is None:
        return ""
    score = float(value)
    if score > 0.2:
        return f"正面 {score:+.2f}"
    if score < -0.2:
        return f"负面 {score:+.2f}"
    return f"中性 {score:+.2f}"


def _examples_sheet(ws: Worksheet, rows: list[Any]) -> None:
    headers = ["序号", "热梗", "来源", "标题", "摘要", "情感", "链接", "作者", "时间"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        values = [
            idx,
            row["term"],
            row["source"],
            row["title"],
            row["snippet"],
            _sentiment_label(row["sentiment"] if "sentiment" in row.keys() else None),
            row["url"],
            row["author"],
            row["published_at"],
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = CENTER if col in (1, 6) else LEFT
        link_cell = ws.cell(row=idx + 1, column=7)
        if row["url"]:
            link_cell.hyperlink = row["url"]
            link_cell.font = LINK_FONT
        ws.row_dimensions[idx + 1].height = 44
    _style_body(ws, 2, len(rows) + 1, len(headers))
    for r in range(2, len(rows) + 2):
        cell = ws.cell(row=r, column=7)
        if cell.hyperlink:
            cell.font = LINK_FONT
    _fit_columns(ws, [6, 16, 8, 34, 48, 12, 44, 14, 16])
    ws.freeze_panes = "C2"
    if rows:
        ws.auto_filter.ref = f"A1:I{len(rows) + 1}"


def _new_terms_sheet(ws: Worksheet, rows: list[Any]) -> None:
    headers = ["序号", "日期", "平台", "新词/热词", "抓取语境", "链接"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        values = [
            idx,
            row["run_date"],
            PLATFORM_NAMES.get(row["platform"], row["platform"]),
            row["term"],
            row["title"],
            row["url"],
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = CENTER if col in (1, 2, 3) else LEFT
        link_cell = ws.cell(row=idx + 1, column=6)
        if row["url"]:
            link_cell.hyperlink = row["url"]
            link_cell.font = LINK_FONT
        ws.row_dimensions[idx + 1].height = 34
    _style_body(ws, 2, len(rows) + 1, len(headers))
    for r in range(2, len(rows) + 2):
        cell = ws.cell(row=r, column=6)
        if cell.hyperlink:
            cell.font = LINK_FONT
    _fit_columns(ws, [6, 12, 8, 20, 60, 42])
    ws.freeze_panes = "D2"
    if rows:
        ws.auto_filter.ref = f"A1:F{len(rows) + 1}"


def _daily_sheet(ws: Worksheet, rows: list[Any]) -> None:
    headers = ["日期", "平台", "热词", "出现次数", "覆盖内容", "权重"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        values = [
            row["run_date"],
            PLATFORM_NAMES.get(row["platform"], row["platform"]),
            row["term"],
            int(row["freq"] or 0),
            int(row["doc_freq"] or 0),
            round(float(row["weight"] or 0), 2),
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = CENTER
    _style_body(ws, 2, len(rows) + 1, len(headers))
    _fit_columns(ws, [12, 10, 22, 10, 10, 10])
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = f"A1:F{len(rows) + 1}"


def _log_sheet(ws: Worksheet, rows: list[Any]) -> None:
    headers = ["日期", "平台", "状态", "条数", "耗时(秒)", "错误"]
    _write_header(ws, 1, headers)
    for idx, row in enumerate(rows, start=1):
        values = [
            row["run_date"],
            PLATFORM_NAMES.get(row["platform"], row["platform"]),
            "成功" if row["status"] == "ok" else "失败",
            int(row["count"] or 0),
            round(float(row["elapsed"] or 0), 2),
            row["error"] or "",
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=idx + 1, column=col, value=value)
            cell.alignment = LEFT if col == 6 else CENTER
    _style_body(ws, 2, len(rows) + 1, len(headers))
    _fit_columns(ws, [12, 10, 8, 8, 10, 60])
    ws.freeze_panes = "A2"


def _save_workbook(wb: Workbook, path: Path) -> Path:
    """先写临时文件再替换，避免目标文件被 Excel 占用时写失败。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.xlsx")
    wb.save(tmp)
    try:
        os.replace(tmp, path)
        return path
    except PermissionError:
        alt = path.with_name(f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
        os.replace(tmp, alt)
        log.warning("目标文件被占用，已另存为：%s", alt)
        return alt


def build_report(
    store: Store,
    week: str,
    cfg: Config,
    mode: str = "weekly",
    output_path: str | Path | None = None,
    run_date: str | None = None,
    candidates_override: list[Any] | None = None,
) -> Path:
    start_d, end_d = parse_week(week)
    start, end = start_d.isoformat(), end_d.isoformat()

    candidates = list(candidates_override) if candidates_override is not None else store.get_candidates(week)
    candidate_terms = {row["term"] for row in candidates}
    examples = [row for row in store.get_examples(week) if row["term"] in candidate_terms]
    daily = store.daily_terms_between(start, end)
    item_count = store.item_count_between(start, end)
    dates = store.distinct_dates_between(start, end) or [start]
    fetch_rows: list[Any] = []
    for d in dates:
        fetch_rows.extend(store.get_fetch_log(d))

    wb = Workbook()
    title = str(cfg.get("report.title", "全网新词与热梗周报"))

    context_rows: list[dict[str, Any]] = []
    context_map: dict[str, str] = {}
    for cand in candidates:
        term = cand["term"]
        for item in store.contexts_for_term(start, end, term, limit=6):
            try:
                extra = json.loads(item["extra"] or "{}")
            except (ValueError, TypeError):
                extra = {}
            snippet = str(extra.get("snippet") or extra.get("content") or "")[:160]
            context = f"{item['title']}｜{snippet}" if snippet else item["title"]
            context_rows.append(
                {
                    "term": term,
                    "platform": item["platform"],
                    "date": item["run_date"],
                    "title": item["title"],
                    "context": context,
                    "url": item["url"] or "",
                }
            )
            context_map.setdefault(
                term,
                f"[{PLATFORM_NAMES.get(item['platform'], item['platform'])}] {context[:90]}",
            )

    ws0 = wb.active
    ws0.title = "概览"
    _overview(ws0, week, candidates, examples, item_count, title, mode=mode)

    _candidates_sheet(
        wb.create_sheet("候选热梗"),
        candidates,
        context_map,
        novelty_weight=float(cfg.get("analysis.weights.novelty", 0.25)),
    )
    _contexts_sheet(wb.create_sheet("词条上下文"), context_rows)
    _examples_sheet(wb.create_sheet("热梗用例"), examples)
    _new_terms_sheet(wb.create_sheet("每日新词"), store.new_terms_with_context(start, end))
    _daily_sheet(wb.create_sheet("每日热词"), daily)
    _log_sheet(wb.create_sheet("抓取日志"), fetch_rows)

    ws0.sheet_properties.tabColor = "1F4E79"
    for name in ("候选热梗", "词条上下文", "热梗用例", "每日新词", "每日热词"):
        wb[name].sheet_properties.tabColor = "2E75B6"

    if output_path is None:
        path = cfg.path("paths.export_dir") / f"热梗周报_{week}.xlsx"
    else:
        path = Path(output_path)
    return _save_workbook(wb, path)
