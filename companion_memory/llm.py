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

from . import i18n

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
    lang: str | None = None,
) -> str:
    """Call an OpenAI-compatible chat completions endpoint, or a mock stub."""
    lang = i18n.resolve_lang(lang)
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
        return mock_response(mock_kind, mock_context or {}, lang=lang)

    cfg = config or LLMConfig.from_env(env)
    if not cfg.api_key:
        raise MissingAPIKeyError(i18n.t(lang, "llm_missing_api_key"))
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
        raise LLMError(
            i18n.t(lang, "llm_http_error", code=exc.code, suffix=suffix)
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(i18n.t(lang, "llm_connect_error", exc=exc)) from exc

    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError(i18n.t(lang, "llm_bad_response_format")) from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMError(i18n.t(lang, "llm_empty_content"))
    return content.strip()


def parse_json_object(
    text: str, *, lang: str | None = None
) -> dict[str, Any]:
    """Extract a JSON object from model output (tolerates `` ```json `` fences)."""
    lang = i18n.resolve_lang(lang)
    if not isinstance(text, str):
        raise ResponseParseError(i18n.t(lang, "llm_parse_not_string"))
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        raise ResponseParseError(i18n.t(lang, "llm_parse_empty"))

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
        i18n.t(
            lang, "llm_parse_failed", snippet=_snippet(stripped, 120)
        )
    )


def mock_response(
    kind: str, context: Mapping[str, Any], *, lang: str | None = None
) -> str:
    """Deterministic offline stub used by ``--mock`` and unit tests."""
    lang = i18n.resolve_lang(lang)
    if kind == "chat":
        snippet = _snippet(str(context.get("message") or ""), 60)
        if not snippet:
            snippet = i18n.t(lang, "mock_chat_fallback")
        return i18n.t(lang, "mock_chat_reply", snippet=snippet)
    if kind == "consolidate":
        snippet = _snippet(str(context.get("last_user_message") or ""), 30)
        if not snippet:
            snippet = i18n.t(lang, "mock_consolidate_snippet_fallback")
        today = _snippet(
            str(context.get("today") or date.today().isoformat()), 20
        )
        payload = {
            "memory_index_lines": [
                i18n.t(
                    lang,
                    "mock_consolidate_index",
                    today=today,
                    snippet=snippet,
                )
            ],
            "files": [
                {
                    "path": "memory/notes.md",
                    "mode": "append",
                    "content": i18n.t(
                        lang, "mock_consolidate_content", snippet=snippet
                    ),
                }
            ],
            "journal": i18n.t(
                lang, "mock_consolidate_journal", snippet=snippet
            ),
        }
        return json.dumps(payload, ensure_ascii=False)
    if kind == "proactive":
        today = _snippet(str(context.get("today") or date.today().isoformat()), 20)
        memory_snippet = _snippet(str(context.get("memory_snippet") or ""), 30)
        if memory_snippet:
            return i18n.t(
                lang,
                "mock_proactive_with_memory",
                today=today,
                snippet=memory_snippet,
            )
        return i18n.t(
            lang, "mock_proactive_without_memory", today=today
        )
    raise ValueError(f"unknown mock kind: {kind!r}")


def _snippet(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > limit:
        collapsed = collapsed[:limit].rstrip() + "…"
    return collapsed
