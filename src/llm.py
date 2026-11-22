"""大模型调用层（AGICTO 平台上的 DeepSeek）。

两个实测约束直接决定了实现方式：
1. deepseek-v4-pro / deepseek-flash 都是思考型输出，max_tokens 给小了会出现
   content 为空、内容全在 reasoning_content 里，所以这里要显式判空并加预算重试；
2. 平台没有稳定的 JSON 模式保证，因此不依赖 response_format，
   统一从返回文本里提取最外层 JSON，并在失败时降级读 reasoning_content。
"""

from __future__ import annotations

import json
import os
import re

from openai import OpenAI

from config import settings


class LLMError(RuntimeError):
    pass


def _client() -> OpenAI:
    key = os.environ.get(settings.AGICTO_API_KEY_ENV)
    if not key:
        raise LLMError(f"环境变量 {settings.AGICTO_API_KEY_ENV} 未设置")
    return OpenAI(
        api_key=key,
        base_url=settings.AGICTO_BASE_URL,
        timeout=settings.LLM_TIMEOUT_SECONDS,
    )


def _extract_json(text: str) -> dict:
    """从模型输出里取最外层 JSON 对象。"""
    if not text:
        raise LLMError("模型输出为空")
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise LLMError(f"未找到 JSON：{text[:120]}")
    return json.loads(cleaned[start : end + 1])


def chat_json(
    system: str, user: str, *, model: str, max_tokens: int, retries: int = 1
) -> dict:
    """要求模型返回 JSON，自动处理思考型模型 content 为空的情况。"""
    client = _client()
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    budget = max_tokens
    last_error = ""

    for attempt in range(retries + 1):
        try:
            resp = client.chat.completions.create(
                model=model, messages=messages, max_tokens=budget
            )
            choice = resp.choices[0].message
            content = (choice.content or "").strip()
            if content:
                return _extract_json(content)
            # content 为空：思考过程吃掉了预算，加预算重试
            reasoning = (getattr(choice, "reasoning_content", "") or "").strip()
            last_error = f"content 为空（第 {attempt + 1} 次，max_tokens={budget}）"
            if reasoning:
                try:
                    return _extract_json(reasoning)
                except LLMError:
                    pass
            budget = int(budget * 1.8)
        except Exception as exc:  # 网络、鉴权、限流都归到这里
            last_error = f"{type(exc).__name__}: {exc}"

    raise LLMError(last_error or "模型调用失败")
