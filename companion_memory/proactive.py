"""Proactive greeting generation.

This module does not run a daemon. Trigger ``python -m companion_memory
proactive`` from an external scheduler (cron, systemd timer, Windows Task
Scheduler, etc.) when you want the bot to reach out first.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from . import i18n, memory
from .llm import LLMConfig, LLMError, complete

_INDEX_LINK_RE = re.compile(r"\s*[（(]\s*详见[^）)]*[）)]\s*$")
_INDEX_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\s+")


def _ensure_home(value: memory.BotHome | str) -> memory.BotHome:
    return value if isinstance(value, memory.BotHome) else memory.BotHome(value)


def _first_fact(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("\ufeff").strip()
        if not stripped or stripped.startswith(("#", ">", "<!--")):
            continue
        if stripped.startswith(("- ", "* ")):
            stripped = stripped[2:].strip()
        if stripped:
            return stripped
    return ""


def _memory_snippet(store: memory.BotHome) -> str:
    """Pick a short fact for the mock greeting, preferring the memory index."""
    candidates = [_first_fact(store.read_memory_index())]
    candidates.append(_first_fact(store.read_wants()))
    for rel_path in store.list_topic_paths():
        candidates.append(_first_fact(store.read_topic(rel_path)))
    for candidate in candidates:
        cleaned = _INDEX_LINK_RE.sub("", candidate).strip()
        cleaned = _INDEX_DATE_RE.sub("", cleaned).strip()
        if cleaned:
            return cleaned[:40].rstrip() + ("…" if len(cleaned) > 40 else "")
    return ""


def build_proactive_messages(
    home: memory.BotHome | str,
    *,
    day: date | str | datetime | None = None,
    lang: str | None = None,
) -> list[dict[str, str]]:
    """Build the prompt that combines persona, memory, and today's date."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    day_obj = memory.coerce_day(day)
    none_text = i18n.t(lang, "chat_none_placeholder")
    soul = store.read_soul().strip() or none_text
    memory_index = store.read_memory_index().strip() or none_text
    wants = store.read_wants().strip()

    topic_blocks = []
    for rel_path in store.list_topic_paths():
        content = store.read_topic(rel_path, lang=lang).strip()
        if content:
            topic_blocks.append(f"### {rel_path}\n{content}")
    journal_entries = store.recent_journal(2)
    journal_text = "\n\n".join(
        f"### {entry_day}\n{text.strip()}" for entry_day, text in journal_entries
    )

    sections = [
        i18n.t(lang, "proactive_instructions"),
        i18n.t(lang, "proactive_soul_header") + soul,
        i18n.t(lang, "proactive_memory_header") + memory_index,
    ]
    if topic_blocks:
        sections.append(
            i18n.t(lang, "proactive_topics_header")
            + "\n\n".join(topic_blocks)
        )
    if wants:
        sections.append(i18n.t(lang, "proactive_wants_header") + wants)
    if journal_text:
        sections.append(i18n.t(lang, "proactive_journal_header") + journal_text)

    user = i18n.t(
        lang,
        "proactive_user",
        day=day_obj.isoformat(),
        weekday=i18n.weekday_name(lang, day_obj.weekday()),
    )
    return [
        {"role": "system", "content": "\n\n".join(sections)},
        {"role": "user", "content": user},
    ]


def generate_proactive(
    home: memory.BotHome | str,
    *,
    mock: bool = False,
    llm_config: LLMConfig | None = None,
    today: date | str | datetime | None = None,
    lang: str | None = None,
) -> str:
    """Generate one proactive greeting line without modifying memory files."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    day_obj = memory.coerce_day(today)
    messages = build_proactive_messages(store, day=day_obj, lang=lang)
    raw = complete(
        messages,
        mock=mock,
        config=llm_config,
        mock_kind="proactive",
        mock_context={
            "today": day_obj.isoformat(),
            "memory_snippet": _memory_snippet(store),
        },
        temperature=0.9,
        lang=lang,
    )
    line = " ".join(raw.split()).strip()
    if not line:
        raise LLMError(i18n.t(lang, "proactive_empty"))
    return line
