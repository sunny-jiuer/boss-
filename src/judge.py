"""评估与关键词提取。

评估已解耦到 src/scoring（规则层 + 模型层 + 加权裁决），这里只保留两个薄封装，
保证调用方（graph.py）不用改签名。

关键词部分仍在本模块：模型只抽技术词，硬性条件与用工性质由结构化字段补齐。
"""

from __future__ import annotations

import re

from config import settings
from src import prompts
from src.llm import LLMError, chat_json
from src.scoring import score as score_record


def _norm(text: str) -> str:
    """比对用归一化：只去空白与全角标点，不改动实际输出内容。"""
    text = re.sub(r"\s+", "", text or "")
    return text.replace("　", "")


def evaluate(record: dict, direction: str) -> dict:
    """返回入表所需字段：置信度、真实性、依据、是否合格、未过的门槛。

    具体逻辑全部在 src/scoring，这里只做字段映射；需要分项明细时直接用 scoring.score()。
    """
    result = score_record(record, direction)
    return {
        "quality": result.total,
        "authenticity": result.verdict,
        "reasons": result.reasons,
        "eligible": result.eligible,
        "gate_failed": result.failed_gates,
    }


def _keyword_hit(term: str, jd_norm: str) -> bool:
    """关键词必须能在 JD 原文里找到：整词、或括号前的核心词。"""
    candidates = {term}
    for sep in ("（", "("):
        if sep in term:
            candidates.add(term.split(sep)[0].strip())
    return any(len(c) >= 2 and _norm(c) in jd_norm for c in candidates)


def extract_keywords(record: dict) -> tuple[list[str], list[str]]:
    """返回 (保留的技术词, 被回验剔除的词)。"""
    jd = record.get("jd", "")
    if not jd.strip():
        return [], []

    user = prompts.KEYWORDS_USER.format(title=record.get("title", ""), jd=jd[:3000])
    try:
        data = chat_json(
            prompts.KEYWORDS_SYSTEM,
            user,
            model=settings.MODEL_KEYWORDS,
            max_tokens=settings.LLM_MAX_TOKENS_KEYWORDS,
            retries=settings.LLM_RETRY,
        )
        terms = [str(t).strip() for t in (data.get("keywords") or []) if str(t).strip()]
    except LLMError:
        return [], []

    jd_norm = _norm(jd)
    kept, dropped = [], []
    for term in terms:
        if term in kept:
            continue
        (kept if _keyword_hit(term, jd_norm) else dropped).append(term)
    return kept[:8], dropped


def employment_type(record: dict) -> str:
    """用工性质按薪资与标签推断，不能一律写"全职"。

    实测：实习岗的 salaryDesc 是"200-250元/天"，标签常带"5天/周""3个月"；
    兼职岗会出现"元/时"。判错会把实习写成全职，属于事实性错误。
    """
    salary = record.get("salary") or ""
    labels = " ".join(record.get("labels") or [])
    if "元/时" in salary:
        return "兼职"
    if "元/天" in salary or "个月" in labels or "天/周" in labels:
        return "实习"
    return "全职"


def hard_conditions(record: dict) -> list[str]:
    """硬性条件全部来自结构化字段，不由模型生成。"""
    conds = [
        record.get("degree") or "学历不限",
        record.get("exp") or "经验不限",
        record.get("city") or "",
        employment_type(record),
    ]
    return [c for c in conds if c]


def compose_keywords(record: dict) -> tuple[list[str], list[str]]:
    """技术词 + 硬性条件，去重后不超过 18 个，顿号分隔写入表格。"""
    tech, dropped = extract_keywords(record)
    merged: list[str] = []
    for term in tech + hard_conditions(record):
        if term and term not in merged:
            merged.append(term)
    return merged[:18], dropped
