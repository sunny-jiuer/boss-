"""评分器自检（v2 六条标准）。

用法：
    .venv/Scripts/python.exe scripts/check_scoring.py          # 只跑门槛与权重，不联网
    .venv/Scripts/python.exe scripts/check_scoring.py --llm    # 再跑 2 条真实样本

门槛测试刻意构造"看起来不错但某一条不满足"的样本，确认一票否决真的生效。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.scoring import gates, rubric, score  # noqa: E402

BASE = {
    "title": "AI应用开发工程师",
    "salary": "15-25K",
    "exp": "经验不限",
    "degree": "本科",
    "company_age_years": 6.0,
    "jd": "岗位职责：使用 LangChain、LangGraph 开发 Agent，负责 RAG 检索增强与 LLM 调用优化，Python 为主。",
    "company": "某某科技有限公司",
    "brand_scale": "100-499人",
    "brand_stage": "B轮",
    "brand_industry": "人工智能",
}

GATE_CASES = [
    ("全部满足", {}, True),
    ("职位名：大模型算法工程师", {"title": "大模型算法工程师"}, True),
    ("职位名：AI Agent 开发", {"title": "AI Agent 开发工程师"}, True),
    ("职位名：AIGC 应用", {"title": "AIGC应用工程师"}, True),
    ("职位名不属于目标方向", {"title": "Java后端开发"}, False),
    ("要求硕士", {"degree": "硕士"}, False),
    ("经验 1-3 年（非不限）", {"exp": "1-3年"}, False),
    ("经验 3-5 年（非不限）", {"exp": "3-5年"}, False),
    ("经验 1 年以内（视为不限）", {"exp": "1年以内"}, True),
    ("未标注经验（按不限处理）", {"exp": ""}, True),
    ("面向在校生", {"exp": "在校/应届"}, False),
    ("实习薪资", {"salary": "200-300元/天"}, False),
    ("公司成立不足 3 年", {"company_age_years": 2.0}, False),
    ("未取到成立时间", {"company_age_years": None}, False),
]


def check_gates() -> int:
    print("=== 硬门槛（一票否决）===")
    failed = 0
    for name, override, expect_pass in GATE_CASES:
        record = {**BASE, **override}
        results = gates.evaluate(record)
        passed = all(g.passed for g in results)
        ok = passed == expect_pass
        detail = "；".join(
            f"{g.label}:{'过' if g.passed else '否(' + g.detail + ')'}" for g in results
        )
        print(f"  [{'OK' if ok else 'FAIL'}] {name} -> 全部通过={passed} | {detail}")
        failed += 0 if ok else 1
    return failed


def check_scoring_math() -> int:
    print("\n=== 计分与配置 ===")
    failed = 0
    tech = rubric.tech_points(BASE)
    print(
        f"  [{'OK' if tech.points >= 52 else 'FAIL'}] 技术栈命中 -> {tech.points}/{tech.max_points}（{tech.note}）"
    )
    failed += 0 if tech.points >= 52 else 1

    company = rubric.company_points(BASE)
    print(
        f"  [{'OK' if company.points == company.max_points else 'FAIL'}] 公司背景 -> {company.points}/{company.max_points}（{company.note}）"
    )
    failed += 0 if company.points == company.max_points else 1

    try:
        rubric._validate(
            {
                "titles": {"include": ["x"]},
                "tech_stack": {"terms": {"a": ["a"]}, "points_by_hits": {1: 60}},
                "rubric": {"jd_concreteness_max": 25, "company_background_max": 10},
            }
        )
        print("  [FAIL] 满分不足 100 的配置没有被拦下")
        failed += 1
    except rubric.RubricError as exc:
        print(f"  [OK] 配置校验生效：{exc}")

    print(f"  置信度阈值：{rubric.threshold()}")
    return failed


def check_llm() -> int:
    payload = json.loads(
        (ROOT / "data" / "stage2_output.json").read_text(encoding="utf-8")
    )
    records = payload.get("accepted", [])[:2]
    if not records:
        print("没有样本可测")
        return 0

    print("\n=== 真实样本（含模型调用）===")
    failed = 0
    for record in records:
        # 样本来自旧流程，没有公司年限；补一个合理值只用于验证流程，不代表真实年限
        record = {**record, "company_age_years": record.get("company_age_years", 6.0)}
        result = score(record, record.get("direction"))
        print(f"\n  {record['title'][:26]} | {record['company']}")
        print(
            f"    置信度 {result.total} | 结论 {result.verdict} | 可入表 {result.eligible} | 来源 {result.source}"
        )
        print(f"    {result.breakdown()}")
        if result.failed_gates:
            print(f"    未过门槛：{result.failed_gates}")
        if result.source == "fallback":
            failed += 1
            print("    [FAIL] 走了兜底")
    return failed


if __name__ == "__main__":
    fails = check_gates() + check_scoring_math()
    if "--llm" in sys.argv:
        fails += check_llm()
    print(f"\n结果：{'全部通过' if fails == 0 else f'{fails} 项未通过'}")
    raise SystemExit(1 if fails else 0)
