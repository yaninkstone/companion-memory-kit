"""Chat turn assembly, response logging, and post-conversation consolidation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from . import i18n, memory
from .llm import LLMConfig, LLMError, complete, parse_json_object

DEFAULT_CONSOLIDATE_EVERY = 6
DEFAULT_RECENT_MESSAGES = 20
DEFAULT_MAX_TOPICS = 3
MAX_USER_MESSAGE_CHARS = 4000


@dataclass(frozen=True)
class TurnContext:
    system_prompt: str
    selected_memory: tuple[str, ...]
    messages: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class TurnResult:
    reply: str
    selected_memory: tuple[str, ...]
    consolidated: bool
    consolidation_error: str | None
    turns_since_consolidate: int
    applied: memory.ApplyResult | None = None


def _ensure_home(value: memory.BotHome | str) -> memory.BotHome:
    return value if isinstance(value, memory.BotHome) else memory.BotHome(value)


def build_system_prompt(
    home: memory.BotHome | str,
    user_message: str,
    *,
    max_topics: int = DEFAULT_MAX_TOPICS,
    lang: str | None = None,
) -> tuple[str, list[str]]:
    """Build the system prompt from SOUL + MEMORY index + matched topics."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    soul = store.read_soul().strip()
    memory_index = store.read_memory_index().strip()
    selected = memory.select_memory_topics(store, user_message, limit=max_topics)

    parts = [i18n.t(lang, "chat_system_intro")]
    if soul:
        parts.append(i18n.t(lang, "chat_persona_header", soul=soul))
    else:
        parts.append(i18n.t(lang, "chat_persona_empty"))
    if memory_index:
        parts.append(i18n.t(lang, "chat_memory_header", index=memory_index))
    else:
        parts.append(i18n.t(lang, "chat_memory_empty"))
    if selected:
        blocks = []
        for rel_path in selected:
            content = store.read_topic(rel_path, lang=lang).strip()
            blocks.append(
                f"### {rel_path}\n"
                f"{content or i18n.t(lang, 'chat_topic_empty_file')}"
            )
        parts.append(i18n.t(lang, "chat_topics_header", blocks="\n\n".join(blocks)))
    parts.append(i18n.t(lang, "chat_response_rules"))
    return "\n\n".join(parts), selected


def build_turn_context(
    home: memory.BotHome | str,
    user_message: str,
    *,
    recent_limit: int = DEFAULT_RECENT_MESSAGES,
    max_topics: int = DEFAULT_MAX_TOPICS,
    lang: str | None = None,
) -> TurnContext:
    """Assemble system prompt + recent history (up to ``recent_limit`` messages)."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    if not isinstance(user_message, str) or not user_message.strip():
        raise ValueError(i18n.t(lang, "chat_message_empty"))
    message = user_message.strip()
    if len(message) > MAX_USER_MESSAGE_CHARS:
        raise ValueError(
            i18n.t(lang, "chat_message_too_long", max=MAX_USER_MESSAGE_CHARS)
        )

    system_prompt, selected = build_system_prompt(
        store, message, max_topics=max_topics, lang=lang
    )
    prior_limit = max(0, int(recent_limit) - 1)
    history = store.read_recent_messages(prior_limit) if prior_limit else []
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt}
    ]
    messages.extend(
        {"role": item["role"], "content": item["content"]} for item in history
    )
    messages.append({"role": "user", "content": message})
    return TurnContext(
        system_prompt=system_prompt,
        selected_memory=tuple(selected),
        messages=tuple(messages),
    )


def build_consolidation_messages(
    home: memory.BotHome | str,
    *,
    recent_limit: int = DEFAULT_RECENT_MESSAGES,
    day: date | str | datetime | None = None,
    lang: str | None = None,
) -> list[dict[str, str]]:
    """Build the single LLM call that turns recent dialogue into memory JSON."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    recent = store.read_recent_messages(recent_limit)
    if not recent:
        raise memory.ConsolidationError(i18n.t(lang, "chat_no_conversation"))

    none_text = i18n.t(lang, "chat_none_placeholder")
    soul = store.read_soul().strip() or none_text
    memory_index = store.read_memory_index().strip() or none_text
    existing_files = list(store.list_topic_paths())
    if store.read_wants().strip():
        existing_files.append(memory.WANTS_FILE)
    files_text = "\n".join(f"- {path}" for path in existing_files) or none_text
    conversation_text = "\n".join(
        i18n.t(
            lang,
            "chat_speaker_line",
            speaker=i18n.t(
                lang,
                "chat_speaker_user" if item["role"] == "user" else "chat_speaker_assistant",
            ),
            content=item["content"],
        )
        for item in recent
    )
    day_text = memory.coerce_day(day).isoformat()

    system = (
        i18n.t(lang, "chat_consolidate_system")
        + i18n.t(lang, "chat_consolidate_soul_header")
        + soul
        + i18n.t(lang, "chat_consolidate_memory_header")
        + memory_index
        + i18n.t(lang, "chat_consolidate_files_header")
        + files_text
    )
    user = i18n.t(
        lang,
        "chat_consolidate_user",
        day_text=day_text,
        conversation_text=conversation_text,
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def consolidate(
    home: memory.BotHome | str,
    *,
    mock: bool = False,
    llm_config: LLMConfig | None = None,
    today: date | str | datetime | None = None,
    recent_limit: int = DEFAULT_RECENT_MESSAGES,
    lang: str | None = None,
) -> memory.ApplyResult:
    """Run one consolidation LLM call, validate its JSON, and write files."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    day = memory.coerce_day(today)
    messages = build_consolidation_messages(
        store, recent_limit=recent_limit, day=day, lang=lang
    )
    recent = store.read_recent_messages(recent_limit)
    last_user = next(
        (item["content"] for item in reversed(recent) if item["role"] == "user"),
        "",
    )
    raw = complete(
        messages,
        mock=mock,
        config=llm_config,
        mock_kind="consolidate",
        mock_context={
            "last_user_message": last_user,
            "today": day.isoformat(),
        },
        temperature=0.2,
        lang=lang,
    )
    data = parse_json_object(raw, lang=lang)
    return memory.apply_consolidation(store, data, day=day, lang=lang)


def consolidate_and_reset(
    home: memory.BotHome | str,
    **kwargs: Any,
) -> memory.ApplyResult:
    """Run consolidation and reset the turn counter on success."""
    store = _ensure_home(home)
    result = consolidate(store, **kwargs)
    store.note_consolidated()
    return result


def run_turn(
    home: memory.BotHome | str,
    user_message: str,
    *,
    mock: bool = False,
    consolidate_every: int = DEFAULT_CONSOLIDATE_EVERY,
    recent_limit: int = DEFAULT_RECENT_MESSAGES,
    max_topics: int = DEFAULT_MAX_TOPICS,
    llm_config: LLMConfig | None = None,
    today: date | str | datetime | None = None,
    lang: str | None = None,
) -> TurnResult:
    """Run one chat turn: assemble, call LLM, log messages, maybe consolidate."""
    lang = i18n.resolve_lang(lang)
    store = _ensure_home(home)
    if not isinstance(consolidate_every, int) or consolidate_every < 0:
        raise ValueError("consolidate_every must be a non-negative integer")
    context = build_turn_context(
        store,
        user_message,
        recent_limit=recent_limit,
        max_topics=max_topics,
        lang=lang,
    )
    message = context.messages[-1]["content"]
    reply = complete(
        list(context.messages),
        mock=mock,
        config=llm_config,
        mock_kind="chat",
        mock_context={"message": message},
        lang=lang,
    )
    store.append_conversation("user", message)
    store.append_conversation("assistant", reply)

    turns = store.turns_since_consolidate() + 1
    if consolidate_every > 0 and turns >= consolidate_every:
        try:
            applied = consolidate_and_reset(
                store,
                mock=mock,
                llm_config=llm_config,
                today=today,
                recent_limit=recent_limit,
                lang=lang,
            )
        except (memory.ConsolidationError, LLMError, OSError) as exc:
            # Keep the turn count so the next turn retries consolidation.
            store.set_turns_since_consolidate(turns)
            return TurnResult(
                reply=reply,
                selected_memory=context.selected_memory,
                consolidated=False,
                consolidation_error=str(exc),
                turns_since_consolidate=turns,
            )
        return TurnResult(
            reply=reply,
            selected_memory=context.selected_memory,
            consolidated=True,
            consolidation_error=None,
            turns_since_consolidate=0,
            applied=applied,
        )

    store.set_turns_since_consolidate(turns)
    return TurnResult(
        reply=reply,
        selected_memory=context.selected_memory,
        consolidated=False,
        consolidation_error=None,
        turns_since_consolidate=turns,
    )
