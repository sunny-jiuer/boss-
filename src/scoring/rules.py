"""非门槛的硬规则：敏感词判可疑、截断扣分。

与 gates.py 的区别：gates 是"要不要收"，这里只影响"分数与结论怎么标"。
"""

from __future__ import annotations

from src.scoring import rubric


def suspicious_hit(record: dict) -> str | None:
    words = rubric.rules_config().get("suspicious_words") or []
    text = (
        f"{record.get('company', '')} {record.get('jd', '')} {record.get('title', '')}"
    )
    return next((w for w in words if w in text), None)


def suspicious_cap() -> int:
    return int(rubric.rules_config().get("suspicious_cap", 50))


def truncate_penalty() -> int:
    return int(rubric.rules_config().get("truncate_penalty", 10))
