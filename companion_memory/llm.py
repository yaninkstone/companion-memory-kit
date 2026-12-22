"""OpenAI-compatible chat completion client using only the standard library.

Environment variables:
    OPENAI_BASE_URL   default https://api.openai.com/v1
    OPENAI_API_KEY    required for real calls
    OPENAI_MODEL      default gpt-4o-mini

``complete(..., mock=True)`` returns deterministic offline stubs for chat
replies, consolidation JSON, and proactive greetings. No network or API key is
needed in mock mode.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT = 60.0


class LLMError(RuntimeError):
    """Raised when a model call fails or returns an unusable response."""


class MissingAPIKeyError(LLMError):
    """Raised when a real call is attempted without OPENAI_API_KEY."""


class ResponseParseError(LLMError):
    """Raised when the model output is not a usable JSON object."""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = DEFAULT_MODEL
    timeout: float = DEFAULT_TIMEOUT

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LLMConfig":
        source = os.environ if env is None else env
        base_url = (source.get("OPENAI_BASE_URL") or DEFAULT_BASE_URL).strip()
        api_key = (source.get("OPENAI_API_KEY") or "").strip()
        model = (source.get("OPENAI_MODEL") or DEFAULT_MODEL).strip()
        return cls(
            base_url=base_url or DEFAULT_BASE_URL,
            api_key=api_key,
            model=model or DEFAULT_MODEL,
        )


def chat_completions_url(base_url: str) -> str:
    """Build a chat completions URL from an OpenAI-compatible base URL."""
    base = base_url.strip().rstrip("/")
    if not base:
        base = DEFAULT_BASE_URL
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def build_chat_body(
    model: str,
    messages: Sequence[Mapping[str, str]],
    *,
    temperature: float = 0.8,
) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [dict(message) for message in messages],
        "temperature": temperature,
    }


def complete(
    messages: Sequence[Mapping[str, str]],
    *,
    mock: bool = False,
    config: LLMConfig | None = None,
    mock_kind: str = "chat",
    mock_context: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    temperature: float = 0.8,
) -> str:
    """Call an OpenAI-compatible chat completions endpoint, or a mock stub."""
    if not messages:
        raise ValueError("messages must not be empty")
    normalized_messages = []
    for message in messages:
        if not isinstance(message, Mapping):
            raise ValueError("each message must be a mapping")
        role = message.get("role")
        content = message.get("content")
        if not isinstance(role, str) or not isinstance(content, str):
            raise ValueError("each message needs string role and content")
        normalized_messages.append({"role": role, "content": content})

    if mock:
        return mock_response(mock_kind, mock_context or {})

    cfg = config or LLMConfig.from_env(env)
    if not cfg.api_key:
        raise MissingAPIKeyError(
            "未设置 OPENAI_API_KEY，无法调用真实模型；本地试用请加 --mock。"
        )
    url = chat_completions_url(cfg.base_url)
    body = build_chat_body(cfg.model, normalized_messages, temperature=temperature)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "companion-memory-kit/0.1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg.timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300].strip()
        except Exception:  # pragma: no cover - best effort only
            detail = ""
        suffix = f": {detail}" if detail else ""
        raise LLMError(f"LLM API 返回 HTTP {exc.code}{suffix}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"无法连接 LLM API: {exc}") from exc

    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM API 响应不符合 OpenAI chat completions 格式") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMError("LLM API 返回了空的回复内容")
    return content.strip()


def parse_json_object(text: str) -> dict[str, Any]:
    """Extract a JSON object from model output (tolerates `` ```json `` fences)."""
    if not isinstance(text, str):
        raise ResponseParseError("模型输出不是字符串")
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        raise ResponseParseError("模型输出为空，无法解析 JSON")

    candidates: list[str] = []
    fenced = re.match(r"^```(?:json|JSON)?\s*(.*?)\s*```$", stripped, re.DOTALL)
    if fenced:
        candidates.append(fenced.group(1).strip())
    candidates.append(stripped)

    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            value = json.loads(stripped[start : end + 1])
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict):
            return value

    raise ResponseParseError(
        "无法从模型输出中解析 JSON 对象：" + _snippet(stripped, 120)
    )


def mock_response(kind: str, context: Mapping[str, Any]) -> str:
    """Deterministic offline stub used by ``--mock`` and unit tests."""
    if kind == "chat":
        snippet = _snippet(str(context.get("message") or ""), 60)
        if not snippet:
            snippet = "今天过得怎么样？"
        return f"（mock 回复）我听见了：{snippet} 我会把这件事记在心里，之后慢慢聊。"
    if kind == "consolidate":
        snippet = _snippet(str(context.get("last_user_message") or ""), 30)
        if not snippet:
            snippet = "今天聊了聊近况"
        payload = {
            "memory_index_lines": [
                f"- 主人最近提到：{snippet}（详见 memory/notes.md）"
            ],
            "files": [
                {
                    "path": "memory/notes.md",
                    "mode": "append",
                    "content": f"## 最近提到\n\n- {snippet}",
                }
            ],
            "journal": f"主人最近提到：{snippet}",
        }
        return json.dumps(payload, ensure_ascii=False)
    if kind == "proactive":
        today = _snippet(str(context.get("today") or date.today().isoformat()), 20)
        memory_snippet = _snippet(str(context.get("memory_snippet") or ""), 30)
        if memory_snippet:
            return f"今天是 {today}。想起你之前说过「{memory_snippet}」，最近还好吗？"
        return f"今天是 {today}，忽然想起你，最近怎么样？"
    raise ValueError(f"unknown mock kind: {kind!r}")


def _snippet(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > limit:
        collapsed = collapsed[:limit].rstrip() + "…"
    return collapsed
