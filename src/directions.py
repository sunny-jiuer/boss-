"""方向配置读取（config/directions.yaml）。

directions.yaml 是唯一的搜索口径来源，代码里不写死关键词与配额。
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from config import settings

CONFIG_PATH = settings.ROOT / "config" / "directions.yaml"


@lru_cache(maxsize=1)
def load_all() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def get(name: str) -> dict:
    """按方向中文名取配置，取不到直接报错，避免默默用错口径。"""
    for d in load_all().get("directions", []):
        if d["name"] == name:
            return d
    raise KeyError(f"directions.yaml 里没有方向：{name}")


def all_directions() -> list[dict]:
    return load_all().get("directions", [])


def options(key: str):
    return load_all().get(key)
