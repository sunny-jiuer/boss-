"""写表：把记录写进工作簿的当日 sheet，保留原有格式。

格式约定全部来自对现有表的实测：
- sheet 名形如 "11月20"（M月D日，不带"日"字）；
- 正文等线 14pt、自动换行、垂直居中、左对齐、细边框，表头同样 14pt 不加粗；
- 列宽 A 23.11 / B 76.66 / C 21.55 / D 11.89 / E 69.33，新增 F、G 收窄；
- D 列单元格只显示公司名，超链接指向公司主页；
- 行高按内容长度估算（现有 382.8 与 226.2 两行用于校准）。

写入语义是「追加 + 幂等」：
一天之内三个方向分三次调用，不能相互覆盖；同一次运行重跑也不应产生重复行，
因此按「公司名 + 岗位名」判断是否已存在，已存在则跳过。
"""

from __future__ import annotations

import datetime as dt
import math
import os
import shutil
from pathlib import Path

import openpyxl
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, Side

from config import settings

HEADERS = [
    "职位名称",
    "JD",
    "岗位职责_关键词",
    "公司名称",
    "公司介绍",
    "置信度",
    "真实性判断",
]
WIDTHS = {
    "A": 23.11,
    "B": 76.66,
    "C": 21.55,
    "D": 11.89,
    "E": 69.33,
    "F": 12.0,
    "G": 16.0,
}
FONT_NAME = "等线"
FONT_SIZE = 14
LINE_HEIGHT = 18.5
MAX_ROW_HEIGHT = 409.0
THIN = Side(style="thin", color="FFBFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def sheet_title(day: dt.date) -> str:
    """与现有表一致：11月20。"""
    return f"{day.month}月{day.day}"


def _norm(text: str) -> str:
    text = str(text or "").replace("...", "").replace("…", "")
    return "".join(text.split()).lower()


def _text_lines(text: str, width: float) -> int:
    if not text:
        return 1
    per_line = max(6, width / 2)  # 一个中文字约等于 2 个宽度单位
    return sum(max(1, math.ceil(len(seg) / per_line)) for seg in str(text).split("\n"))


def _row_height(record: dict) -> float:
    cells = [
        (f"{record.get('title', '')}\n{record.get('salary', '')}", WIDTHS["A"]),
        (record.get("jd", ""), WIDTHS["B"]),
        ("、".join(record.get("keywords", [])), WIDTHS["C"]),
        (record.get("company", ""), WIDTHS["D"]),
        (record.get("company_intro", ""), WIDTHS["E"]),
        (record.get("authenticity", ""), WIDTHS["G"]),
    ]
    lines = max(_text_lines(text, width) for text, width in cells)
    return min(MAX_ROW_HEIGHT, max(24.0, lines * LINE_HEIGHT + 6))


def _style_header(ws) -> None:
    for idx, name in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=idx, value=name)
        cell.font = Font(name=FONT_NAME, size=FONT_SIZE)
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="left")
        cell.border = BORDER


def _ensure_sheet(wb, title: str):
    """当日 sheet 不存在就以最近一个 sheet 为样式模板新建，并清掉模板带来的旧数据。"""
    if title in wb.sheetnames:
        return wb[title], False
    template = wb[wb.sheetnames[-1]]
    ws = wb.copy_worksheet(template)
    ws.title = title
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row - 1)
    return ws, True


def _existing_pairs(ws) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for row in range(2, ws.max_row + 1):
        title = str(ws.cell(row=row, column=1).value or "").split("\n")[0]
        company = str(ws.cell(row=row, column=4).value or "").split("\n")[0]
        if title or company:
            pairs.add((_norm(company), _norm(title)))
    return pairs


def write_day_sheet(
    path: Path, records: list[dict], day: dt.date | None = None
) -> dict:
    """追加写入当日 sheet，已存在的「公司+岗位」跳过。"""
    day = day or dt.date.today()
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"目标表不存在：{path}")

    settings.ensure_dirs()
    backup = (
        settings.BACKUP_DIR
        / f"{path.stem}_{dt.datetime.now():%Y%m%d_%H%M%S}{path.suffix}"
    )
    shutil.copy2(path, backup)

    wb = openpyxl.load_workbook(path)
    title = sheet_title(day)
    ws, created = _ensure_sheet(wb, title)
    _style_header(ws)
    for col, width in WIDTHS.items():
        ws.column_dimensions[col].width = width

    existing = _existing_pairs(ws)
    row_idx = ws.max_row + 1 if ws.max_row >= 2 else 2
    written, skipped = 0, 0

    for record in records:
        pair = (_norm(record.get("company", "")), _norm(record.get("title", "")))
        if pair in existing:
            skipped += 1
            continue

        ws.cell(
            row=row_idx,
            column=1,
            value=f"{record.get('title', '')}\n{record.get('salary', '')}",
        )
        ws.cell(row=row_idx, column=2, value=record.get("jd", ""))
        ws.cell(row=row_idx, column=3, value="、".join(record.get("keywords", [])))

        company_cell = ws.cell(row=row_idx, column=4, value=record.get("company", ""))
        url = record.get("company_url") or ""
        if url:
            company_cell.hyperlink = url
            company_cell.font = Font(
                name=FONT_NAME, size=FONT_SIZE, color="0563C1", underline="single"
            )

        ws.cell(row=row_idx, column=5, value=record.get("company_intro", ""))
        score_cell = ws.cell(row=row_idx, column=6, value=record.get("quality"))
        score_cell.number_format = "0"
        ws.cell(row=row_idx, column=7, value=record.get("authenticity", ""))

        for col in range(1, len(HEADERS) + 1):
            cell = ws.cell(row=row_idx, column=col)
            if col != 4 or not url:
                cell.font = Font(name=FONT_NAME, size=FONT_SIZE)
            cell.alignment = Alignment(
                wrap_text=True, vertical="center", horizontal="left"
            )
            cell.border = BORDER

        ws.row_dimensions[row_idx].height = _row_height(record)
        existing.add(pair)
        row_idx += 1
        written += 1

    last_row = ws.max_row
    if last_row >= 2:
        ws.conditional_formatting.add(
            f"F2:F{last_row}",
            ColorScaleRule(
                start_type="num",
                start_value=0,
                start_color="F8696B",
                mid_type="num",
                mid_value=70,
                mid_color="FFEB84",
                end_type="num",
                end_value=100,
                end_color="63BE7B",
            ),
        )

    # 先写临时文件再原子替换：中途被强杀也不会留下半截损坏的原表
    tmp = path.with_name(f"{path.stem}.tmp{path.suffix}")
    wb.save(tmp)
    os.replace(tmp, path)
    return {
        "sheet": title,
        "rows": written,
        "skipped": skipped,
        "created": created,
        "total_rows": last_row - 1 if last_row >= 2 else 0,
        "backup": str(backup),
        "path": str(path),
    }
