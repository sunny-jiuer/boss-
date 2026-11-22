"""口径：读配置、算技术栈分、算公司背景分、裁决真实性。

v2 起总分是"置信度"，由三部分构成：技术栈覆盖（最多 60）+ 职责具体度（25）+ 公司背景（15）。
硬门槛（职位名/经验/学历/公司年限）不参与计分，而是一票否决——这是刻意的：
一条本科可投、公司 5 年、技术栈对口的岗位，不能因为"经验写了 3-5 年"就被算成 79 分放进来。
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from config import settings
from src.scoring.types import DimensionScore

CONFIG_PATH = settings.ROOT / "config" / "scoring.yaml"
VERDICTS = ("可信", "待核验", "可疑")


class RubricError(ValueError):
    """配置本身有问题。"""


@lru_cache(maxsize=1)
def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    _validate(config)
    return config


def _validate(config: dict) -> None:
    if "titles" not in config or not config["titles"].get("include"):
        raise RubricError("scoring.yaml 缺少 titles.include（标准1）")
    if "tech_stack" not in config:
        raise RubricError("scoring.yaml 缺少 tech_stack（标准4）")
    points = config["tech_stack"].get("points_by_hits") or {}
    term_count = len(config["tech_stack"].get("terms") or {})
    max_points = max(int(v) for v in points.values()) if points else 0
    rubric = config.get("rubric") or {}
    total = (
        max_points
        + int(rubric.get("jd_concreteness_max", 0))
        + int(rubric.get("company_background_max", 0))
    )
    if total != 100:
        raise RubricError(
            f"置信度满分是 {total}，必须凑成 100（技术栈{max_points}+职责+公司）"
        )
    if term_count == 0:
        raise RubricError("tech_stack.terms 为空")


def threshold() -> int:
    return int(load_config().get("confidence_threshold", 80))


def tech_terms() -> dict[str, list[str]]:
    return load_config()["tech_stack"]["terms"]


def tech_hits(record: dict) -> dict[str, bool]:
    """按技术栈分组做文本匹配：JD + 岗位技能标签 + 关键词一起看。"""
    haystack = " ".join(
        [
            str(record.get("jd") or ""),
            " ".join(record.get("skills") or []),
            " ".join(record.get("keywords") or []),
            str(record.get("title") or ""),
        ]
    ).lower()
    hits = {}
    for key, words in tech_terms().items():
        hits[key] = any(w.lower() in haystack for w in words)
    return hits


def tech_points(record: dict) -> DimensionScore:
    hits = tech_hits(record)
    count = sum(1 for v in hits.values() if v)
    table = {
        int(k): int(v) for k, v in load_config()["tech_stack"]["points_by_hits"].items()
    }
    points = table.get(count, max(table.values()) if table else 0)
    max_points = max(table.values()) if table else 0
    hit_names = [k for k, v in hits.items() if v]
    return DimensionScore(
        key="tech_stack",
        label="技术栈覆盖",
        max_points=max_points,
        points=points,
        note=("命中 " + "/".join(hit_names)) if hit_names else "一项未命中",
    )


def company_points(record: dict) -> DimensionScore:
    rubric = load_config().get("rubric") or {}
    fields = rubric.get("company_background_fields") or []
    max_points = float(rubric.get("company_background_max", 15))
    if not fields:
        return DimensionScore("company_background", "公司背景", max_points, 0)
    filled = [f for f in fields if str(record.get(f) or "").strip()]
    points = max_points * len(filled) / len(fields)
    return DimensionScore(
        key="company_background",
        label="公司背景",
        max_points=max_points,
        points=points,
        note=f"信息齐全 {len(filled)}/{len(fields)}",
    )


CONCRETENESS_LEVELS = (0, 25, 50, 75, 100)


def concreteness_points(ratio: int) -> DimensionScore:
    """模型给 0-100 的"职责具体度"达成度，这里折算成分制并吸附到档位。

    档位化是为了消除阈值边界抖动：25 分制下模型给 79 或 80 就差 1 分，
    总分正好在 80 线上反复横跳；吸附到 75 后同一份 JD 得分稳定。
    """
    max_points = float(
        (load_config().get("rubric") or {}).get("jd_concreteness_max", 20)
    )
    ratio = max(0, min(100, int(ratio)))
    ratio = min(CONCRETENESS_LEVELS, key=lambda level: abs(level - ratio))
    return DimensionScore(
        "jd_concreteness",
        "职责具体度",
        max_points,
        max_points * ratio / 100,
        note=f"模型达成度 {ratio}",
    )


def verdict_from_signals(signals: dict[str, bool]) -> str:
    config = load_config()
    rule = config.get("verdict") or {}
    suspicious = config["signals"]["suspicious"].keys()
    unverified = config["signals"]["unverified"].keys()
    if any(signals.get(name) for name in suspicious):
        return rule.get("any_suspicious", "可疑")
    if sum(1 for name in unverified if signals.get(name)) >= int(
        rule.get("unverified_at", 2)
    ):
        return "待核验"
    return rule.get("otherwise", "可信")


def band_of(total: int) -> str:
    for band in load_config().get("bands") or []:
        if total >= int(band["min"]):
            return band["label"]
    return ""


def gates_config() -> dict:
    return load_config()


def rules_config() -> dict:
    """非门槛硬规则：敏感词、截断扣分、可疑封顶。"""
    return load_config().get("rules") or {}


def signals_config() -> dict:
    return load_config().get("signals") or {}
