"""去重库（SQLite）。

设计口径（用户已确认）：
1. 抓过的岗位第二天不再抓 —— 只要抓过详情就登记，无论后续是否入表；
2. 同一公司当日最多 1 条 —— 按 company_id（encryptBrandId）判断，比公司名可靠；
3. 库只是去重索引，xlsx 才是交付真源，因此库理论上可从表格重建。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterable

from config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id      TEXT PRIMARY KEY,
    company_id  TEXT,
    company     TEXT,
    title       TEXT,
    direction   TEXT,
    first_seen  TEXT NOT NULL,
    accepted    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company_id);
CREATE TABLE IF NOT EXISTS runs (
    run_date    TEXT PRIMARY KEY,
    started     TEXT,
    finished    TEXT,
    accepted    INTEGER,
    rejected    INTEGER,
    note        TEXT
);
"""


@contextmanager
def connect():
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def seen_ids() -> set[str]:
    """历史抓过的全部 job_id，用于一次性过滤候选。"""
    with connect() as conn:
        return {row["job_id"] for row in conn.execute("SELECT job_id FROM jobs")}


def mark_seen(cards: Iterable[dict], run_date: str, direction: str) -> int:
    """登记已抓岗位；重复登记不报错。"""
    rows = [
        (
            c["job_id"],
            c.get("company_id", ""),
            c.get("company", ""),
            c.get("title", ""),
            direction,
            run_date,
            0,
        )
        for c in cards
        if c.get("job_id")
    ]
    if not rows:
        return 0
    with connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO jobs(job_id, company_id, company, title, direction, first_seen, accepted)"
            " VALUES(?,?,?,?,?,?,?)",
            rows,
        )
    return len(rows)


def companies_used_on(run_date: str) -> set[str]:
    """当天已收录的公司，用于「同一公司当日最多 1 条」。"""
    with connect() as conn:
        return {
            row["company_id"]
            for row in conn.execute(
                "SELECT company_id FROM jobs WHERE accepted = 1 AND first_seen = ? AND company_id != ''",
                (run_date,),
            )
        }


def mark_accepted(job_ids: Iterable[str]) -> None:
    ids = [(jid,) for jid in job_ids if jid]
    if not ids:
        return
    with connect() as conn:
        conn.executemany("UPDATE jobs SET accepted = 1 WHERE job_id = ?", ids)


def company_history_count(company_id: str) -> int:
    """该公司历史出现次数，阶段2 用于排序降权。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE company_id = ?", (company_id,)
        ).fetchone()
        return row["n"] if row else 0


def save_run(
    run_date: str,
    started: str,
    finished: str,
    accepted: int,
    rejected: int,
    note: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO runs(run_date, started, finished, accepted, rejected, note)"
            " VALUES(?,?,?,?,?,?)",
            (run_date, started, finished, accepted, rejected, note),
        )


# ---------- 历史表基线 ----------

def _norm(text: str) -> str:
    """公司名/岗位名比对用归一化：去空白、去截断省略号、统一大小写。"""
    text = (text or "").replace("\u3000", " ")
    text = text.replace("...", "").replace("…", "")
    return "".join(text.split()).lower()


def historical_pairs(xlsx_path) -> set[tuple[str, str]]:
    """从工作簿所有 sheet 读出 (公司名, 岗位名) 组合，用于内容级去重。

    表格里没有岗位链接，只有公司链接，所以岗位级去重要靠"公司名+岗位名"这个组合。
    """
    import openpyxl

    pairs: set[tuple[str, str]] = set()
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows(min_row=2, max_col=5, values_only=True):
                title = (row[0] or "").split("\n")[0] if row[0] else ""
                company = (row[3] or "").split("\n")[0] if row[3] else ""
                if title and company:
                    pairs.add((_norm(company), _norm(title)))
    finally:
        wb.close()
    return pairs


def company_ids_in_sheet(xlsx_path) -> dict[str, str]:
    """从表格的公司超链接里还原 (公司名 -> encryptBrandId)，给历史公司建索引。"""
    import re

    import openpyxl

    result: dict[str, str] = {}
    wb = openpyxl.load_workbook(xlsx_path)
    try:
        for ws in wb.worksheets:
            for row in range(2, ws.max_row + 1):
                cell = ws.cell(row=row, column=4)
                url = cell.hyperlink.target if cell.hyperlink else ""
                company = (str(cell.value).split("\n")[0]) if cell.value else ""
                match = re.search(r"/gongsi/([^./?]+)", url or "")
                if company and match:
                    result[company] = match.group(1)
    finally:
        wb.close()
    return result


def seed_from_sheet(xlsx_path) -> int:
    """把历史表格里的公司登记进去重库，避免新抓岗位与已有记录撞公司。"""
    import datetime as dt

    mapping = company_ids_in_sheet(xlsx_path)
    if not mapping:
        return 0
    today = dt.date.today().isoformat()
    rows = [
        (f"seed:{cid}", cid, name, "", "seed", today, 0)
        for name, cid in mapping.items()
    ]
    with connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO jobs(job_id, company_id, company, title, direction, first_seen, accepted)"
            " VALUES(?,?,?,?,?,?,?)",
            rows,
        )
    return len(rows)
