"""评分器唯一入口。

流程：
    1. 硬门槛（职位名 / 经验 / 学历 / 公司年限）—— 一票否决，不合格就不入表
    2. 技术栈覆盖 —— 按命中组数给分（0-60）
    3. 职责具体度 —— 模型给达成度，折算 25 分
    4. 公司背景 —— 结构化字段齐全度，15 分
    5. 置信度 = 三项之和；< 阈值（默认 80）不入表
    6. 真实性 —— 模型判信号，代码裁决；命中敏感词直接可疑，且总分封顶

对外只暴露 score(record, direction=None) -> ScoreResult。
"""

from __future__ import annotations

from src.llm import LLMError
from src.scoring import gates as gates_mod
from src.scoring import llm_judge
from src.scoring import rubric
from src.scoring import rules
from src.scoring.types import ScoreResult

__all__ = ["score", "ScoreResult", "rubric", "gates_mod"]


def _fallback_concreteness(record: dict) -> int:
    """模型不可用时按 JD 长度粗估，宁可低也不虚高。"""
    length = len((record.get("jd") or "").strip())
    return max(10, min(70, length // 12))


def score(record: dict, direction: str | None = None) -> ScoreResult:
    config = rubric.load_config()
    threshold = rubric.threshold()

    gates = gates_mod.evaluate(record)

    tech = rubric.tech_points(record)
    company = rubric.company_points(record)

    try:
        concreteness, signals, reasons = llm_judge.judge(record)
        source = "llm"
    except LLMError as exc:
        concreteness = _fallback_concreteness(record)
        signals, reasons, source = (
            {},
            [f"模型评估失败，按 JD 长度估算：{exc}"[:44]],
            "fallback",
        )

    parts = [tech, rubric.concreteness_points(concreteness), company]
    total = int(round(sum(p.points for p in parts)))

    verdict = rubric.verdict_from_signals(signals)
    hit = rules.suspicious_hit(record)
    if hit:
        verdict = "可疑"
        reasons = [f"命中敏感词：{hit}"] + reasons
    if verdict == "可疑":
        cap = rules.suspicious_cap()
        if total > cap:
            total = cap
            reasons.append(f"判为可疑，置信度封顶 {cap}")

    if record.get("jd_truncated"):
        penalty = rules.truncate_penalty()
        total = max(0, total - penalty)
        reasons.append(f"JD 被站点截断，扣 {penalty} 分")

    return ScoreResult(
        total=total,
        verdict=verdict,
        reasons=reasons[:3],
        parts=parts,
        gates=gates,
        signals=signals,
        source=source,
        band=rubric.band_of(total),
        threshold=threshold,
    )
