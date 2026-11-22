"""用 v2 六条标准重扫当日 sheet：不合格的行删除，合格的行更新置信度与结论。

为什么要重扫：这张表是旧口径（"JD 写得好不好"）写的，现在口径变成"这个岗能不能投"，
不重扫会留下两套标准混在一张表里。

用法：
    .venv/Scripts/python.exe scripts/rescore_today.py            # 交互确认前先预览
    .venv/Scripts/python.exe scripts/rescore_today.py --apply    # 真正删行并保存
"""

import datetime as dt
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openpyxl.styles import Font  # noqa: E402
import openpyxl  # noqa: E402

from config import settings  # noqa: E402
from src.api import BossApi  # noqa: E402
from src.browser import BossSession  # noqa: E402
from src.scoring import score  # noqa: E402
from src.sheet import sheet_title  # noqa: E402

DEGREES = {
    "学历不限",
    "初中及以下",
    "中专",
    "中技",
    "高中",
    "大专",
    "本科",
    "硕士",
    "博士",
}
EXP_PATTERN = re.compile(r"^(\d+-\d+年|\d+年以内|经验不限|在校|应届|无经验)$")


def parse_row(ws, row: int) -> dict:
    """把表格一列行还原成评分器需要的记录。学历与经验在关键词列里。"""
    title_cell = str(ws.cell(row, 1).value or "")
    title = title_cell.split("\n")[0]
    salary = title_cell.split("\n")[1] if "\n" in title_cell else ""

    keywords = [
        k.strip() for k in str(ws.cell(row, 3).value or "").split("、") if k.strip()
    ]
    degree = next((k for k in keywords if k in DEGREES), "")
    exp = next((k for k in keywords if EXP_PATTERN.match(k)), "")

    link = ws.cell(row, 4).hyperlink.target if ws.cell(row, 4).hyperlink else ""
    company_id = ""
    match = re.search(r"/gongsi/([^./?]+)", link or "")
    if match:
        company_id = match.group(1)

    return {
        "row": row,
        "title": title,
        "salary": salary,
        "jd": str(ws.cell(row, 2).value or ""),
        "keywords": keywords,
        "company": str(ws.cell(row, 4).value or ""),
        "company_intro": str(ws.cell(row, 5).value or ""),
        "company_id": company_id,
        "degree": degree,
        "exp": exp,
        "labels": keywords,
        "brand_scale": "",
        "brand_stage": "",
        "brand_industry": "",
        "company_age_years": None,
    }


def main() -> int:
    apply_changes = "--apply" in sys.argv
    path = settings.TARGET_XLSX
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet_title(dt.date.today())]

    rows = [parse_row(ws, r) for r in range(2, ws.max_row + 1)]
    print(f"待重扫 {len(rows)} 行")

    # 公司档案：按公司去重，一页取一次
    unique_ids = {r["company_id"] for r in rows if r["company_id"]}
    profiles: dict[str, dict] = {}
    with BossSession(headless=False) as session:
        api = BossApi(session.page)
        for index, cid in enumerate(sorted(unique_ids), start=1):
            profiles[cid] = api.company_profile(cid)
            print(
                f"  [{index}/{len(unique_ids)}] {cid[:12]} -> 成立 {profiles[cid].get('founded') or '未知'} "
                f"({profiles[cid].get('age_years')} 年) | 规模 {profiles[cid].get('scale') or '-'}"
            )
            api.polite_pause()

    for row in rows:
        profile = profiles.get(row["company_id"], {})
        row["company_age_years"] = profile.get("age_years")
        row["brand_scale"] = profile.get("scale") or ""
        row["brand_stage"] = profile.get("stage") or ""
        row["brand_industry"] = profile.get("industry") or ""
        if profile.get("intro") and not row["company_intro"]:
            row["company_intro"] = profile["intro"]

    def work(row: dict) -> tuple[dict, object]:
        return row, score(row, row["title"])

    with ThreadPoolExecutor(max_workers=settings.LLM_WORKERS) as pool:
        scored = list(pool.map(work, rows))

    keep, drop = [], []
    for row, result in scored:
        verdict = "可疑" if result.verdict == "可疑" else result.verdict
        line = (
            f"  行{row['row']:>2} {row['title'][:22]:<24} 置信度 {result.total:>3} | "
            f"{result.band:<4} | {verdict:<3} | 门槛 {'√' if not result.failed_gates else '×'}"
            f"{'' if not result.failed_gates else ' ' + '/'.join(result.failed_gates)}"
        )
        print(line)
        if result.eligible and verdict != "可疑":
            keep.append((row, result))
        else:
            reason = "、".join(result.failed_gates) or (
                "真实性可疑" if verdict == "可疑" else f"置信度 {result.total} < 80"
            )
            drop.append((row, reason))

    print(f"\n保留 {len(keep)} 条，删除 {len(drop)} 条")
    for row, reason in drop:
        print(f"  删除 行{row['row']} {row['title'][:20]}：{reason}")

    if not apply_changes:
        print("\n预览模式，未改动文件。加 --apply 执行删除与更新。")
        return 0
    if not drop and not keep:
        print("无可处理内容")
        return 0

    backup = (
        settings.BACKUP_DIR / f"职位记录_rescore_{dt.datetime.now():%Y%m%d_%H%M%S}.xlsx"
    )
    shutil.copy2(path, backup)
    print(f"\n备份：{backup}")

    # 先更新保留行的置信度与结论，再从下往上删行
    for row, result in keep:
        cell = ws.cell(row["row"], 6)
        cell.value = result.total
        cell.number_format = "0"
        ws.cell(row["row"], 7).value = result.verdict
        if row["company_id"]:
            d = ws.cell(row["row"], 4)
            d.font = Font(name="等线", size=14, color="0563C1", underline="single")

    for row, _reason in sorted(drop, key=lambda item: item[0]["row"], reverse=True):
        ws.delete_rows(row["row"], 1)

    wb.save(path)
    print(f"已保存：{path}（保留 {len(keep)} 行，删除 {len(drop)} 行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
