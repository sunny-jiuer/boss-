"""每日正式入口：三个方向各 10 条，写入桌面正式表。

运行顺序：
1. 把历史表格里的公司登记进去重库（保证新抓岗位不和已有记录撞公司）；
2. 逐方向跑图：search -> ... -> write；
3. 汇总每次运行结果写 logs/run_日期.json。

用户已确认的口径：某方向不足 10 条不跨方向补位，缺口如实记录。
"""

import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from src import control, directions, store  # noqa: E402
from src.api import BossApi  # noqa: E402
from src.browser import BossSession  # noqa: E402
from src.graph import build_graph, new_state  # noqa: E402


def main() -> int:
    settings.ensure_dirs()
    control.clear_stop()
    target = str(settings.TARGET_XLSX)
    started = dt.datetime.now()
    deadline = time.monotonic() + settings.RUN_TIMEOUT_MINUTES * 60

    # 同日多次运行时，已抓岗位由去重库过滤，本次只补充新岗位；
    # 要求每次新增量落在 10-30 区间，这里对配置的目标配额合计做校验。
    total_quota = sum(int(cfg["quota"]) for cfg in directions.all_directions())
    if not 10 <= total_quota <= 30:
        print(
            f"[配置错误] 各方向配额合计 {total_quota}，须在 10-30 之间"
            f"（同日多次运行每次新增量要求），请调整 config/directions.yaml"
        )
        return 2
    print(f"[配额] 本次目标合计 {total_quota} 条（要求区间 10-30）")

    seeded = store.seed_from_sheet(target)
    print(f"[seed] 历史表公司登记 {seeded} 家")

    summary: list[dict] = []
    with BossSession(headless=False) as session:
        session.open_search(directions.all_directions()[0]["query"])
        # 登录等待也受总时限约束，避免「登录 5 分钟 + 采集 25 分钟」叠加失控
        remaining = int(deadline - time.monotonic())
        if not session.wait_for_login(timeout=max(30, min(300, remaining))):
            if control.should_stop():
                print("[停止] 用户取消，本次运行终止")
                return 0
            print("[停止] 未登录，本次不采集")
            return 1

        api = BossApi(session.page)
        graph = build_graph(api, target)

        for cfg in directions.all_directions():
            if control.should_stop():
                print("[停止] 收到停止信号，不再开始后续方向")
                break
            if time.monotonic() >= deadline:
                print(f"[超时] 已超过 {settings.RUN_TIMEOUT_MINUTES} 分钟，不再开始后续方向")
                break
            print(f"\n{'=' * 20} 方向：{cfg['name']}，配额 {cfg['quota']} {'=' * 20}")
            state = new_state(
                cfg["name"], int(cfg["quota"]), target_xlsx=target, deadline=deadline
            )
            result = graph.invoke(state)
            summary.append(
                {
                    "direction": cfg["name"],
                    "quota": cfg["quota"],
                    "counters": result.get("counters", {}),
                    "accepted": [
                        {
                            "title": r["title"],
                            "company": r["company"],
                            "quality": r["quality"],
                            "authenticity": r["authenticity"],
                        }
                        for r in result.get("accepted", [])
                    ],
                    "rejected": result.get("rejected", []),
                    "errors": result.get("errors", []),
                }
            )

    finished = dt.datetime.now()
    total = sum(item["counters"].get("accepted", 0) for item in summary)
    rejected_total = sum(len(item["rejected"]) for item in summary)
    notes = "；".join(
        f"{i['direction']} 缺口 {i['counters'].get('gap', 0)}"
        for i in summary
        if i["counters"].get("gap")
    )
    store.save_run(
        started.date().isoformat(),
        started.isoformat(timespec="seconds"),
        finished.isoformat(timespec="seconds"),
        total,
        rejected_total,
        notes,
    )

    log_path = settings.LOG_DIR / f"run_{started:%Y%m%d}.json"
    log_path.write_text(
        json.dumps(
            {
                "started": started.isoformat(timespec="seconds"),
                "finished": finished.isoformat(timespec="seconds"),
                "elapsed_seconds": round((finished - started).total_seconds(), 1),
                "total_accepted": total,
                "directions": summary,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        f"\n[完成] 共收录 {total} 条，用时 {round((finished - started).total_seconds() / 60, 1)} 分钟"
    )
    print(f"[日志] {log_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
