"""页面内容提取：详情页与公司页都是服务端直出，按中文锚点取文本。

为什么不按 class 取：BOSS 的 class 带构建哈希（形如 data-v-6460f456），改版即失效；
"职位描述 / 公司简介 / 企业名称 / 成立时间" 这些中文标签反而稳定。
JD 优先用容器 `.job-sec-text`，取不到再退到文本切片。
"""

from __future__ import annotations

import datetime as dt
import re
import time

# 公司页头部徽标，形如「未融资20-99人广告营销」「0-20人社交网络与媒体」
SCALE_RE = r"(少于\d+人|\d+-\d+人|\d+人以上|\d+人及以上)"
STAGE_RE = r"(未融资|不需要融资|天使轮|A轮|B轮|C轮|D轮及以上|已上市)"
BADGE_RE = re.compile(
    r"(?:未融资|不需要融资|天使轮|A轮|B轮|C轮|D轮及以上|已上市)?"
    r"(?:少于\d+人|\d+-\d+人|\d+人以上|\d+人及以上)"
    r"(?P<industry>[^\n|]{2,14})"
)


def wait_for(page, selector: str, timeout: int = 20) -> bool:
    """轮询等待元素出现，不依赖固定 sleep。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(selector).count() > 0:
                return True
        except Exception:
            pass
        page.wait_for_timeout(500)
    return False


def _slice(body: str, start_kw: str, end_kws: list[str], use_last: bool = False) -> str:
    idx = body.rfind(start_kw) if use_last else body.find(start_kw)
    if idx < 0:
        return ""
    tail = body[idx + len(start_kw) :]
    cuts = [tail.find(k) for k in end_kws if tail.find(k) >= 0]
    if cuts:
        tail = tail[: min(cuts)]
    return tail.strip()


def _find(body: str, pattern: str) -> str:
    match = re.search(pattern, body)
    return match.group(1) if match else ""


def _parse_badge(body: str) -> tuple[str, str, str]:
    """从头部徽标里取 (融资阶段, 规模, 行业)。"""
    stage = _find(body, STAGE_RE)
    scale = _find(body, SCALE_RE)
    industry = ""
    match = BADGE_RE.search(" ".join(body[:600].split()))
    if match:
        industry = match.group("industry").strip()
    return stage, scale, industry


def job_text(page) -> str:
    """详情页的职位描述原文。"""
    if wait_for(page, ".job-sec-text", timeout=20):
        try:
            text = page.locator(".job-sec-text").first.inner_text()
            if text.strip():
                return text.strip()
        except Exception:
            pass
    body = page.inner_text("body")
    return _slice(
        body, "职位描述", ["竞争力分析", "公司基本信息", "工商信息", "查看更多信息"]
    )


def _parse_founded(body: str) -> tuple[str, float | None]:
    """从工商信息里取成立时间，并算出运营年限。

    实测公司页文本形如："成立时间： | 2015-07-23 | 企业类型： ..."
    取不到就返回 (空, None)，由门槛判定为"未取到成立时间"而不放行。
    """
    marker = "成立时间："
    idx = body.find(marker)
    if idx < 0:
        return "", None

    tail = body[idx + len(marker) :]
    for stop in (
        "企业类型",
        "经营状态",
        "注册资本",
        "注册地址",
        "营业期限",
        "所属地区",
    ):
        cut = tail.find(stop)
        if cut >= 0:
            tail = tail[:cut]

    text = " ".join(tail.split())
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        year, month, day = (int(g) for g in match.groups())
    else:
        match = re.search(r"(\d{4})年(\d{1,2})月", text)
        if not match:
            return text, None
        year, month, day = int(match.group(1)), int(match.group(2)), 1

    try:
        founded = dt.date(year, month, day)
    except ValueError:
        return text, None
    age = (dt.date.today() - founded).days / 365.25
    return founded.isoformat(), round(age, 1)


def company_profile(page) -> dict:
    """公司页：完整公司名、公司简介、成立时间与运营年限、规模/融资/行业。"""
    wait_for(page, ".company-info-box", timeout=20)
    body = page.inner_text("body")
    intro = _slice(
        body,
        "公司简介",
        ["公司相册", "工商信息", "招聘职位", "查看更多信息"],
        use_last=True,
    )

    full_name = ""
    marker = "企业名称："
    idx = body.find(marker)
    if idx >= 0:
        tail = body[idx + len(marker) :]
        for stop in ("法定代表人", "成立时间", "企业类型"):
            cut = tail.find(stop)
            if cut >= 0:
                tail = tail[:cut]
        full_name = " ".join(tail.split())

    founded, age_years = _parse_founded(body)
    stage, scale, industry = _parse_badge(body)
    return {
        "full_name": full_name,
        "intro": intro,
        "founded": founded,
        "age_years": age_years,
        "scale": scale,
        "stage": stage,
        "industry": industry,
    }
