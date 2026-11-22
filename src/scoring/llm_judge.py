"""模型层：只取"职责具体度达成度"和"信号真假"，不参与计分与裁决。"""

from __future__ import annotations

from config import settings
from src.llm import LLMError, chat_json
from src.scoring import prompt, rubric

_TRUE = {"true", "yes", "1", "是", "命中"}
_FALSE = {"false", "no", "0", "否", "未命中"}


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    return True if text in _TRUE else False if text in _FALSE else False


def judge(record: dict) -> tuple[int, dict[str, bool], list[str]]:
    """返回 (职责具体度 0-100, 信号真假, 模型依据)。"""
    system, user = prompt.build(record)
    data = chat_json(
        system,
        user,
        model=settings.MODEL_JUDGE,
        max_tokens=settings.LLM_MAX_TOKENS_JUDGE,
        retries=settings.LLM_RETRY,
    )

    try:
        concreteness = int(float(data.get("jd_concreteness")))
    except (TypeError, ValueError):
        raise LLMError("模型未给出 jd_concreteness")
    concreteness = max(0, min(100, concreteness))

    signal_keys = set(rubric.signals_config().get("suspicious", {})) | set(
        rubric.signals_config().get("unverified", {})
    )
    signals = {
        key: _as_bool(value)
        for key, value in (data.get("signals") or {}).items()
        if key in signal_keys
    }

    reasons = [str(r)[:20] for r in (data.get("reasons") or [])][:3]
    return concreteness, signals, reasons
