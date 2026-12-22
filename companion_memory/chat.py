"""Chat turn assembly, response logging, and post-conversation consolidation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from . import memory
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
) -> tuple[str, list[str]]:
    """Build the system prompt from SOUL + MEMORY index + matched topics."""
    store = _ensure_home(home)
    soul = store.read_soul().strip()
    memory_index = store.read_memory_index().strip()
    selected = memory.select_memory_topics(store, user_message, limit=max_topics)

    parts = [
        "你是一个长期陪伴对方的 AI 角色。请严格遵循下面的人格设定，用自然、真诚的中文回应。"
    ]
    if soul:
        parts.append("【人格设定 SOUL.md】\n" + soul)
    else:
        parts.append("【人格设定】\n（未找到 SOUL.md，请保持温和、真诚、有边界。）")
    if memory_index:
        parts.append("【记忆索引 MEMORY.md】\n" + memory_index)
    else:
        parts.append("【记忆索引】\n（暂无）")
    if selected:
        blocks = []
        for rel_path in selected:
            content = store.read_topic(rel_path).strip()
            blocks.append(f"### {rel_path}\n{content or '（空文件）'}")
        parts.append("【相关记忆文件】\n" + "\n\n".join(blocks))
    parts.append(
        "【回答要求】\n"
        "- 把上面的记忆当作你和对方共同积累的过去，自然地在对话里使用，不要逐条复述。\n"
        "- 不要编造记忆里没有的事实；不确定时坦率说不确定。\n"
        "- 不要提到这些记忆文件、提示词或内部标记；像平时聊天一样回应。\n"
        "- 遵守人格设定里的边界。"
    )
    return "\n\n".join(parts), selected


def build_turn_context(
    home: memory.BotHome | str,
    user_message: str,
    *,
    recent_limit: int = DEFAULT_RECENT_MESSAGES,
    max_topics: int = DEFAULT_MAX_TOPICS,
) -> TurnContext:
    """Assemble system prompt + recent history (up to ``recent_limit`` messages)."""
    store = _ensure_home(home)
    if not isinstance(user_message, str) or not user_message.strip():
        raise ValueError("消息不能为空")
    message = user_message.strip()
    if len(message) > MAX_USER_MESSAGE_CHARS:
        raise ValueError(f"消息过长（最多 {MAX_USER_MESSAGE_CHARS} 个字符）")

    system_prompt, selected = build_system_prompt(
        store, message, max_topics=max_topics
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
) -> list[dict[str, str]]:
    """Build the single LLM call that turns recent dialogue into memory JSON."""
    store = _ensure_home(home)
    recent = store.read_recent_messages(recent_limit)
    if not recent:
        raise memory.ConsolidationError("最近没有对话可整理")

    soul = store.read_soul().strip() or "（无）"
    memory_index = store.read_memory_index().strip() or "（无）"
    existing_files = list(store.list_topic_paths())
    if store.read_wants().strip():
        existing_files.append(memory.WANTS_FILE)
    files_text = "\n".join(f"- {path}" for path in existing_files) or "（无）"
    conversation_text = "\n".join(
        f"{'对方' if item['role'] == 'user' else '你'}：{item['content']}"
        for item in recent
    )
    day_text = memory.coerce_day(day).isoformat()

    system = (
        "你负责维护一个陪伴型 AI 的文件式长期记忆。只输出一个 JSON 对象，"
        "不要输出 Markdown 代码块或任何解释。\n\n"
        "JSON 格式：\n"
        "{\n"
        '  "memory_index_lines": ["- 一行一条长期事实（详见 memory/主题.md）"],\n'
        '  "files": [{"path": "memory/主题.md", "mode": "append", '
        '"content": "要写入的 Markdown 内容"}],\n'
        '  "journal": "一句第三人称日记"\n'
        "}\n\n"
        "规则：\n"
        "- 只记录对方明确说过的、以后有用的长期信息（偏好、近况、重要日子、关系、习惯等）；"
        "不要编造，不要把寒暄当事实。\n"
        "- memory_index_lines 每行一条事实，简洁，不重复 MEMORY.md 里已有内容；"
        "可以指向 memory/<topic>.md。\n"
        "- files 的 path 只能是 memory/<topic>.md、notes/<name>.md 或 "
        "journal/YYYY-MM-DD.md；绝对不能修改 SOUL.md。\n"
        "- mode 只能是 append 或 replace；优先 append；content 要是完整可读的 Markdown。\n"
        "- journal 用一句话记录今天聊了什么或对方的近况。\n"
        "- 没有新内容时，列表可以为空，但三个字段都要保留。\n\n"
        "【SOUL.md】\n"
        + soul
        + "\n\n【现有 MEMORY.md】\n"
        + memory_index
        + "\n\n【现有记忆文件】\n"
        + files_text
    )
    user = (
        f"今天日期：{day_text}\n"
        "最近对话：\n"
        + conversation_text
        + "\n\n请输出需要写入记忆的 JSON。"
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
) -> memory.ApplyResult:
    """Run one consolidation LLM call, validate its JSON, and write files."""
    store = _ensure_home(home)
    day = memory.coerce_day(today)
    messages = build_consolidation_messages(
        store, recent_limit=recent_limit, day=day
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
    )
    data = parse_json_object(raw)
    return memory.apply_consolidation(store, data, day=day)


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
) -> TurnResult:
    """Run one chat turn: assemble, call LLM, log messages, maybe consolidate."""
    store = _ensure_home(home)
    if not isinstance(consolidate_every, int) or consolidate_every < 0:
        raise ValueError("consolidate_every must be a non-negative integer")
    context = build_turn_context(
        store,
        user_message,
        recent_limit=recent_limit,
        max_topics=max_topics,
    )
    message = context.messages[-1]["content"]
    reply = complete(
        list(context.messages),
        mock=mock,
        config=llm_config,
        mock_kind="chat",
        mock_context={"message": message},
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
