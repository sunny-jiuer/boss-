"""LangGraph 图：完整采集流水线。

    START -> search -> filter -> detail -> evaluate -> keywords -> decide -> write -> report -> END

节点职责：
- search   列表接口取候选卡片
- filter   去重库过滤 + 历史表内容级去重 + 方向词校验
- detail   详情接口取 JD 与公司介绍原文
- evaluate 质量分 + 真实性判断（并发）
- keywords 技术词抽取与回验 + 硬性条件补齐（并发）
- decide   可疑剔除、同公司当日去重、按配额取舍
- write    写入当日 sheet
- report   汇总
"""

from __future__ import annotations

import datetime as dt
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from langgraph.graph import END, START, StateGraph

from config import settings
from src import control, directions, judge, selectors, sheet, store
from src.api import ApiError, BossApi
from src.state import AgentState, JobCard, JobRecord


def _compile_word_patterns(words: list[str]) -> list[re.Pattern[str]]:
    """方向词 -> 大小写无关、带词边界的正则。

    纯子串匹配会让 AI 命中 Training、RAG 命中 storage；
    而只加英文词边界又会误杀 AI应用 / LLM应用 这类中英混写标题，
    所以只在英文词前后排除小写字母，并容许复数 s。
    """
    return [
        re.compile(r"(?<![a-z])" + re.escape(word.lower()) + r"s?(?![a-z])")
        for word in words
    ]


# ---------- 字段映射 ----------


def to_card(raw: dict, direction: str) -> JobCard:
    """接口卡片 -> 内部卡片。只取值，不改写。"""
    return {
        "job_id": raw.get("encryptJobId", ""),
        "security_id": raw.get("securityId", ""),
        "title": raw.get("jobName", ""),
        "salary": raw.get("salaryDesc", ""),
        "company": raw.get("brandName", ""),
        "company_id": raw.get("encryptBrandId", ""),
        "city": raw.get("cityName", ""),
        "area": raw.get("areaDistrict", ""),
        "exp": raw.get("jobExperience") or "",
        "degree": raw.get("jobDegree") or "",
        "skills": raw.get("skills") or [],
        "labels": raw.get("jobLabels") or [],
        "brand_industry": raw.get("brandIndustry") or "",
        "brand_scale": raw.get("brandScaleName") or "",
        "brand_stage": raw.get("brandStageName") or "",
        "direction": direction,
    }


def to_record(card: JobCard, jd: str, profile: dict, run_date: str) -> JobRecord:
    """卡片 + JD 原文 + 公司档案 -> 一条完整记录。

    职位名、薪资、城市、经验、学历来自列表卡片（明文、稳定）；
    JD 来自详情页 DOM；公司名与公司介绍来自公司页 DOM。
    """
    # 列表里的品牌名会被截断成 "xxx..."，公司页工商信息里的全名优先；
    # 但公司页也可能取不到，所以只在"更长且不带省略号"时才替换。
    card_name = (card["company"] or "").strip()
    profile_name = (profile.get("full_name") or "").strip()
    if (
        profile_name
        and "..." not in profile_name
        and len(profile_name) >= len(card_name.rstrip("."))
    ):
        company = profile_name
    else:
        company = card_name.rstrip(".")
    return {
        "job_id": card["job_id"],
        "title": card["title"],
        "salary": card["salary"],
        "jd": jd,
        "company": company,
        "company_id": card["company_id"],
        "company_intro": (profile.get("intro") or "").strip(),
        "founded": profile.get("founded") or "",
        "company_age_years": profile.get("age_years"),
        "city": card["city"],
        "area": card["area"],
        "exp": card["exp"],
        "degree": card["degree"],
        "skills": card["skills"],
        "labels": card["labels"],
        "brand_industry": card["brand_industry"],
        "brand_scale": card["brand_scale"],
        "brand_stage": card["brand_stage"],
        "job_url": f"{settings.BASE_URL}/job_detail/{card['job_id']}.html",
        "company_url": f"{settings.BASE_URL}/gongsi/{card['company_id']}.html"
        if card["company_id"]
        else "",
        "direction": card["direction"],
        "first_seen": run_date,
        "jd_truncated": selectors.TRUNCATE_MARK in jd,
        "quality": 0,
        "authenticity": "",
        "reasons": [],
        "keywords": [],
        "eligible": True,
        "gate_failed": [],
    }


# ---------- 节点 ----------


def make_search_node(api: BossApi) -> Callable[[AgentState], dict]:
    def search_node(state: AgentState) -> dict:
        cfg = directions.get(state["direction"])
        query = cfg["query"]
        want = int(state.get("quota", 3)) + settings.CANDIDATE_BUFFER
        cards: list[JobCard] = []
        seen_ids: set[str] = set()
        errors: list[dict] = list(state.get("errors", []))
        page = 1
        try:
            for page in range(1, settings.SEARCH_MAX_PAGES + 1):
                jobs, has_more = api.search(
                    query, page=page, page_size=30, city=settings.CITY_CODE or None
                )
                before = len(cards)
                for job in jobs:
                    job_id = job.get("encryptJobId")
                    if not job_id or job_id in seen_ids:
                        continue
                    seen_ids.add(job_id)
                    cards.append(to_card(job, state["direction"]))
                added = len(cards) - before
                print(
                    f"[search] 「{query}」第 {page} 页新增 {added} 条，"
                    f"累计 {len(cards)} 条，hasMore={has_more}"
                )
                if not has_more or len(cards) >= want or added == 0:
                    break
                if control.should_stop():
                    print("[search] 收到停止信号，不再翻页")
                    break
                api.polite_pause()
        except ApiError as exc:
            # 翻页中途失败时保留已取到的候选，不整批丢弃
            errors.append({"node": "search", "error": f"第 {page} 页：{exc}"})
            print(f"[search] 第 {page} 页失败，保留已取到的 {len(cards)} 条：{exc}")
        return {
            "candidates": cards,
            "errors": errors,
            "counters": {**state.get("counters", {}), "search_raw": len(cards)},
        }

    return search_node


def make_filter_node(target_xlsx: str) -> Callable[[AgentState], dict]:
    def filter_node(state: AgentState) -> dict:
        cfg = directions.get(state["direction"])
        include = _compile_word_patterns(cfg.get("include") or [])
        exclude = _compile_word_patterns(cfg.get("exclude") or [])
        seen = store.seen_ids()
        try:
            history = store.historical_pairs(target_xlsx)
        except Exception as exc:  # 表格被占用等异常不该阻断采集
            print(f"[filter] 历史表读取失败，跳内容级去重：{exc}")
            history = set()

        kept: list[JobCard] = []
        rejected: list[dict] = list(state.get("rejected", []))
        before = len(rejected)
        for card in state.get("candidates", []):
            title = card["title"]
            title_l = title.lower()
            pair = (store._norm(card["company"]), store._norm(title))
            if card["job_id"] in seen:
                rejected.append(
                    {"job_id": card["job_id"], "title": title, "reason": "历史已抓过"}
                )
                continue
            if pair in history:
                rejected.append(
                    {
                        "job_id": card["job_id"],
                        "title": title,
                        "reason": "与历史记录同公司同岗位",
                    }
                )
                continue
            if include and not any(p.search(title_l) for p in include):
                rejected.append(
                    {
                        "job_id": card["job_id"],
                        "title": title,
                        "reason": "标题不命中方向词",
                    }
                )
                continue
            if exclude and any(p.search(title_l) for p in exclude):
                rejected.append(
                    {"job_id": card["job_id"], "title": title, "reason": "命中排除词"}
                )
                continue
            kept.append(card)

        print(f"[filter] 保留 {len(kept)} 条，剔除 {len(rejected) - before} 条")
        return {
            "candidates": kept,
            "rejected": rejected,
            "counters": {**state.get("counters", {}), "filtered": len(kept)},
        }

    return filter_node


def make_detail_node(api: BossApi) -> Callable[[AgentState], dict]:
    def detail_node(state: AgentState) -> dict:
        quota = int(state.get("quota", 3))
        target = quota + settings.CANDIDATE_BUFFER
        run_date = state["run_date"]
        deadline = float(state.get("deadline") or 0.0)
        records: list[JobRecord] = []
        rejected: list[dict] = list(state.get("rejected", []))
        errors: list[dict] = list(state.get("errors", []))
        fetched: list[JobCard] = []
        ok_cards: list[JobCard] = []
        consecutive_fail = 0

        for card in state.get("candidates", []):
            if len(fetched) >= target:
                break
            if control.should_stop():
                print("[detail] 收到停止信号，停止继续抓取详情，已抓到的继续走完流程")
                break
            if deadline and time.monotonic() >= deadline:
                print("[detail] 已达总时限，停止继续抓取详情，已抓到的继续走完流程")
                break
            try:
                jd = api.job_text(card["job_id"])
                profile = api.company_profile(card["company_id"])
            except Exception as exc:  # 页面超时、被拦、结构变化都归到这里
                consecutive_fail += 1
                errors.append({"job_id": card["job_id"], "error": str(exc)})
                rejected.append(
                    {
                        "job_id": card["job_id"],
                        "title": card["title"],
                        "reason": f"详情失败：{exc}",
                    }
                )
                if consecutive_fail >= settings.CONSECUTIVE_FAIL_LIMIT:
                    print(
                        f"[detail] 连续失败 {consecutive_fail} 次，判定异常并停止本批"
                    )
                    break
                continue

            consecutive_fail = 0
            fetched.append(card)
            record = to_record(card, jd, profile, run_date)
            if not record["jd"]:
                rejected.append(
                    {
                        "job_id": card["job_id"],
                        "title": card["title"],
                        "reason": "JD 为空",
                    }
                )
                continue
            ok_cards.append(card)
            records.append(record)
            print(
                f"[detail] {record['title'][:30]} | {record['salary']} | {record['company'][:14]} | JD {len(record['jd'])} 字"
            )
            api.polite_pause()

        # 只登记真正取到 JD 的岗位：详情页没渲染出来导致的空 JD 属于偶发故障，
        # 登记进去会让这条岗位永久拉黑，第二天也补不回来。
        store.mark_seen(ok_cards, run_date, state["direction"])
        return {
            "records": records,
            "rejected": rejected,
            "errors": errors,
            "counters": {**state.get("counters", {}), "detail_ok": len(records)},
        }

    return detail_node


def make_evaluate_node() -> Callable[[AgentState], dict]:
    def evaluate_node(state: AgentState) -> dict:
        direction = state["direction"]
        records = state.get("records", [])
        if not records:
            return {"records": []}

        def work(record: JobRecord) -> JobRecord:
            return {**record, **judge.evaluate(record, direction)}

        # 收到停止信号就不再等待剩余请求，只保留已完成的结果；
        # 结果按原始候选序恢复，避免配额取舍被打乱。
        done: dict[int, JobRecord] = {}
        with ThreadPoolExecutor(max_workers=settings.LLM_WORKERS) as pool:
            futures = {pool.submit(work, r): i for i, r in enumerate(records)}
            for future in as_completed(futures):
                if control.should_stop():
                    for f in futures:
                        f.cancel()
                    print("[evaluate] 收到停止信号，只保留已完成的结果")
                    break
                done[futures[future]] = future.result()
        results = [done[i] for i in sorted(done)]

        for r in results:
            print(
                f"[evaluate] {r['title'][:24]} | 质量 {r['quality']} | {r['authenticity']} | {r['reasons']}"
            )
        return {"records": results}

    return evaluate_node


def make_keywords_node() -> Callable[[AgentState], dict]:
    def keywords_node(state: AgentState) -> dict:
        records = state.get("records", [])
        if not records:
            return {"records": []}

        def work(record: JobRecord) -> JobRecord:
            keywords, dropped = judge.compose_keywords(record)
            return {**record, "keywords": keywords, "_dropped": len(dropped)}

        done: dict[int, JobRecord] = {}
        with ThreadPoolExecutor(max_workers=settings.LLM_WORKERS) as pool:
            futures = {pool.submit(work, r): i for i, r in enumerate(records)}
            for future in as_completed(futures):
                if control.should_stop():
                    for f in futures:
                        f.cancel()
                    print("[keywords] 收到停止信号，只保留已完成的结果")
                    break
                done[futures[future]] = future.result()
        results = [done[i] for i in sorted(done)]

        for r in results:
            print(
                f"[keywords] {r['title'][:24]} | {len(r['keywords'])} 个词，回验剔除 {r.pop('_dropped', 0)} 个"
            )
        return {"records": results}

    return keywords_node


def make_decide_node() -> Callable[[AgentState], dict]:
    def decide_node(state: AgentState) -> dict:
        quota = int(state.get("quota", 3))
        run_date = state["run_date"]
        used = store.companies_used_on(run_date)
        accepted: list[JobRecord] = []
        rejected: list[dict] = list(state.get("rejected", []))

        for record in state.get("records", []):
            if not record.get("eligible", True):
                failed = "、".join(record.get("gate_failed") or []) or "硬门槛"
                rejected.append(
                    {
                        "job_id": record["job_id"],
                        "title": record["title"],
                        "reason": f"硬门槛未过：{failed}",
                    }
                )
                continue
            if record.get("authenticity") == "可疑":
                rejected.append(
                    {
                        "job_id": record["job_id"],
                        "title": record["title"],
                        "reason": "真实性可疑，不入表",
                    }
                )
                continue
            if record.get("company_id") and record["company_id"] in used:
                rejected.append(
                    {
                        "job_id": record["job_id"],
                        "title": record["title"],
                        "reason": "同公司当日已收录",
                    }
                )
                continue
            if len(accepted) >= quota:
                rejected.append(
                    {
                        "job_id": record["job_id"],
                        "title": record["title"],
                        "reason": "超出方向配额",
                    }
                )
                continue
            accepted.append(record)
            if record.get("company_id"):
                used.add(record["company_id"])

        gap = max(0, quota - len(accepted))
        note = f"，缺口 {gap} 条（不跨方向补位）" if gap else ""
        print(f"[decide] 收录 {len(accepted)}/{quota}{note}")
        return {
            "accepted": accepted,
            "rejected": rejected,
            "counters": {
                **state.get("counters", {}),
                "accepted": len(accepted),
                "gap": gap,
            },
        }

    return decide_node


def make_write_node() -> Callable[[AgentState], dict]:
    def write_node(state: AgentState) -> dict:
        accepted = state.get("accepted", [])
        if not accepted:
            print("[write] 无记录可写，跳过")
            return {}
        target = state.get("target_xlsx") or str(settings.TARGET_XLSX)
        day = dt.date.fromisoformat(state["run_date"])
        summary = sheet.write_day_sheet(target, accepted, day)
        store.mark_accepted([r["job_id"] for r in accepted])
        print(
            f"[write] sheet「{summary['sheet']}」写入 {summary['rows']} 行 -> {summary['path']}"
        )
        print(f"[write] 备份 {summary['backup']}")
        return {"counters": {**state.get("counters", {}), "written": summary["rows"]}}

    return write_node


def report_node(state: AgentState) -> dict:
    c = state.get("counters", {})
    print(
        "\n[report] 候选 {raw} / 过滤 {filt} / 详情 {det} / 收录 {acc} / 写入 {wri} / 缺口 {gap}".format(
            raw=c.get("search_raw", 0),
            filt=c.get("filtered", 0),
            det=c.get("detail_ok", 0),
            acc=c.get("accepted", 0),
            wri=c.get("written", 0),
            gap=c.get("gap", 0),
        )
    )
    for r in state.get("rejected", []):
        print(f"  - 剔除 {r['title'][:26]}｜{r['reason']}")
    return {}


def route_after_filter(state: AgentState) -> str:
    return "detail" if state.get("candidates") else "report"


# ---------- 组装 ----------


def build_graph(api: BossApi, target_xlsx: str | None = None):
    target = target_xlsx or str(settings.TARGET_XLSX)
    graph = StateGraph(AgentState)
    graph.add_node("search", make_search_node(api))
    graph.add_node("filter", make_filter_node(target))
    graph.add_node("detail", make_detail_node(api))
    graph.add_node("evaluate", make_evaluate_node())
    graph.add_node("keywords", make_keywords_node())
    graph.add_node("decide", make_decide_node())
    graph.add_node("write", make_write_node())
    graph.add_node("report", report_node)

    graph.add_edge(START, "search")
    graph.add_edge("search", "filter")
    graph.add_conditional_edges(
        "filter", route_after_filter, {"detail": "detail", "report": "report"}
    )
    graph.add_edge("detail", "evaluate")
    graph.add_edge("evaluate", "keywords")
    graph.add_edge("keywords", "decide")
    graph.add_edge("decide", "write")
    graph.add_edge("write", "report")
    graph.add_edge("report", END)
    return graph.compile()


def new_state(
    direction: str,
    quota: int,
    target_xlsx: str | None = None,
    deadline: float | None = None,
) -> AgentState:
    return {
        "run_date": dt.date.today().isoformat(),
        "direction": direction,
        "quota": quota,
        "target_xlsx": target_xlsx or "",
        "deadline": deadline or 0.0,
        "candidates": [],
        "records": [],
        "accepted": [],
        "rejected": [],
        "counters": {},
        "errors": [],
    }
