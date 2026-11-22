"""评分器的数据契约。

total 现在是"置信度"（0-100），不是以前那个"JD 写得好不好"的分数。
eligible 才是入表依据：硬门槛全过 且 置信度 >= 阈值。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class DimensionScore:
    key: str  # tech_stack / jd_concreteness / company_background
    label: str
    max_points: float  # 该项满分
    points: float  # 实得
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "max": self.max_points,
            "points": round(self.points, 1),
            "note": self.note,
        }


@dataclass
class GateResult:
    key: str  # title / experience / education / company_age
    label: str
    passed: bool
    detail: str = ""


@dataclass
class ScoreResult:
    total: int  # 置信度 0-100
    verdict: str  # 真实性：可信 / 待核验 / 可疑
    reasons: list[str] = field(default_factory=list)
    parts: list[DimensionScore] = field(default_factory=list)
    gates: list[GateResult] = field(default_factory=list)
    signals: dict[str, bool] = field(default_factory=dict)
    source: str = "llm"  # llm / fallback / rule
    band: str = ""
    threshold: int = 80

    @property
    def failed_gates(self) -> list[str]:
        return [g.label for g in self.gates if not g.passed]

    @property
    def eligible(self) -> bool:
        """入表条件：硬门槛全过 + 置信度达标。"""
        return not self.failed_gates and self.total >= self.threshold

    def breakdown(self) -> str:
        parts = [f"{p.label} {p.points:.0f}/{p.max_points:.0f}" for p in self.parts]
        gates = " ".join(f"{g.label}{'√' if g.passed else '×'}" for g in self.gates)
        return f"{' | '.join(parts)} || 门槛: {gates}"

    def as_dict(self) -> dict:
        return {
            "confidence": self.total,
            "eligible": self.eligible,
            "verdict": self.verdict,
            "band": self.band,
            "threshold": self.threshold,
            "source": self.source,
            "reasons": self.reasons,
            "failed_gates": self.failed_gates,
            "gates": [
                {"key": g.key, "label": g.label, "passed": g.passed, "detail": g.detail}
                for g in self.gates
            ],
            "signals": self.signals,
            "parts": [p.as_dict() for p in self.parts],
        }
