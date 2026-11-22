"""硬门槛：一票否决。

四条门槛全部只看结构化字段与标题文本，不需要模型——
这样"经验写了 3-5 年"这种硬事实不会被模型的判断模糊掉。
"""

from __future__ import annotations

from src.scoring import rubric
from src.scoring.types import GateResult


def check_title(record: dict, config: dict) -> GateResult:
    # 去掉空格再比：站点标题里空格位置不固定，如「AI 产品经理」「AI 应用开发」
    title = "".join(str(record.get("title") or "").lower().split())
    words = ["".join(w.lower().split()) for w in config["titles"]["include"]]
    hit = next((w for w in words if w in title), None)
    return GateResult(
        "title",
        "职位名方向",
        bool(hit),
        f"命中「{hit}」"
        if hit
        else f"标题「{record.get('title', '')[:20]}」不属于目标方向",
    )


def check_experience(record: dict, config: dict) -> GateResult:
    """标准2「经验不限」按白名单执行。

    只看站点标注的 exp 字段，不做推断：
    - 命中在校/应届/实习/见习，或薪资按天/按小时，直接否；
    - 写了"经验不限/无经验/1年以内"才放行；
    - 写了 1-3年/3-5年 这类年限要求，一律不放；
    - exp 为空视为未标注，按不限处理。
    """
    exp = str(record.get("exp") or "").strip()
    salary = str(record.get("salary") or "")
    labels = " ".join(record.get("labels") or [])
    rule = config.get("experience") or {}

    for marker in rule.get("exclude_markers", []):
        if marker in exp or marker in labels:
            return GateResult("experience", "经验要求", False, f"命中「{marker}」")
    for marker in rule.get("exclude_salary_markers", []):
        if marker in salary:
            return GateResult(
                "experience", "经验要求", False, f"薪资形态「{marker}」视为实习/兼职"
            )

    allowed = rule.get("allowed") or []
    if exp and allowed and not any(word in exp for word in allowed):
        return GateResult("experience", "经验要求", False, f"要求「{exp}」，非经验不限")

    return GateResult("experience", "经验要求", True, f"经验「{exp or '未标注'}」")


def check_education(record: dict, config: dict) -> GateResult:
    degree = str(record.get("degree") or "").strip()
    rule = config.get("education") or {}
    for marker in rule.get("rejected_markers", []):
        if marker in degree:
            return GateResult("education", "学历要求", False, f"要求{marker}")
    if not degree:
        return GateResult("education", "学历要求", True, "未标注学历，按不限处理")
    return GateResult("education", "学历要求", True, f"要求{degree}")


def check_company_age(record: dict, config: dict) -> GateResult:
    min_years = float((config.get("company_age") or {}).get("min_years", 3))
    age = record.get("company_age_years")
    if age is None:
        return GateResult("company_age", "公司运营年限", False, "未取到公司成立时间")
    try:
        age_value = float(age)
    except (TypeError, ValueError):
        return GateResult("company_age", "公司运营年限", False, f"成立时间异常：{age}")
    if age_value < min_years:
        return GateResult(
            "company_age",
            "公司运营年限",
            False,
            f"成立 {age_value:.1f} 年，不足 {min_years:.0f} 年",
        )
    return GateResult("company_age", "公司运营年限", True, f"成立 {age_value:.1f} 年")


def evaluate(record: dict) -> list[GateResult]:
    config = rubric.gates_config()
    return [
        check_title(record, config),
        check_experience(record, config),
        check_education(record, config),
        check_company_age(record, config),
    ]
