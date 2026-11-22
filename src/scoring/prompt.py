"""提示词：模型只负责两件它擅长的事。

1. 判断这份 JD 的职责写得具体到什么程度（0-100 达成度，代码折算成 25 分）；
2. 判断几个真实性信号的真假。

技术栈覆盖、经验、学历、公司年限这些能查到的事实，一律不给模型判断——
它们由结构化字段与公司工商信息决定，模型猜错就会把不该收的岗放进来。
"""

from __future__ import annotations

from src.scoring import rubric


def build(record: dict) -> tuple[str, str]:
    signals = rubric.signals_config()
    signal_lines = "\n".join(
        f"- {key}（{'可疑' if kind == 'suspicious' else '待核验'}）：{desc}"
        for kind in ("suspicious", "unverified")
        for key, desc in (signals.get(kind) or {}).items()
    )
    signal_keys = list(signals.get("suspicious", {})) + list(
        signals.get("unverified", {})
    )

    system = f"""你是 AI 岗位信息质检员。只输出 JSON，不要解释。

任务一：给 jd_concreteness 一个档位分，只能是 0 / 25 / 50 / 75 / 100 之一。
- 100：写清技术栈、模块、交付物，能直接判断日常做什么
- 75：主要职责清楚，但缺技术细节或交付物
- 50：只有方向性描述，看不出具体做什么
- 25：套话为主，靠关键词堆出来的职责
- 0：几句话带过、明显复制粘贴、无实质内容

档位只取这五个值，不要给 79 这类中间数。

任务二：对下列每个信号给 true / false，只依据页面上的表面证据。
{signal_lines}

严格输出 JSON：
{{"jd_concreteness": 0,
 "signals": {{{", ".join(f'"{k}": false' for k in signal_keys)}}},
 "reasons": ["不超过 15 字的依据，最多 3 条"]}}"""

    user = f"""【岗位】{record.get("title", "")}
【薪资】{record.get("salary", "")}
【城市】{record.get("city", "")}｜经验 {record.get("exp") or "不限"}｜学历 {record.get("degree") or "不限"}
【公司】{record.get("company", "")}｜规模 {record.get("brand_scale") or "未知"}｜行业 {record.get("brand_industry") or "未知"}
【公司介绍】{(record.get("company_intro") or "无")[:600]}
【JD】
{(record.get("jd") or "")[:3000]}"""
    return system, user
