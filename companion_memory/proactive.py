"""Proactive greeting generation.

This module does not run a daemon. Trigger ``python -m companion_memory
proactive`` from an external scheduler (cron, systemd timer, Windows Task
Scheduler, etc.) when you want the bot to reach out first.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from . import memory
from .llm import LLMConfig, LLMError, complete

_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_INDEX_LINK_RE = re.compile(r"\s*[（(]\s*详见[^）)]*[）)]\s*$")


def _ensure_home(value: memory.BotHome | str) -> memory.BotHome:
    return value if isinstance(value, memory.BotHome) else memory.BotHome(value)


def _first_fact(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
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
        if cleaned:
            return cleaned[:40].rstrip() + ("…" if len(cleaned) > 40 else "")
    return ""


def build_proactive_messages(
    home: memory.BotHome | str,
    *,
    day: date | str | datetime | None = None,
) -> list[dict[str, str]]:
    """Build the prompt that combines persona, memory, and today's date."""
    store = _ensure_home(home)
    day_obj = memory.coerce_day(day)
    soul = store.read_soul().strip() or "（无）"
    memory_index = store.read_memory_index().strip() or "（无）"
    wants = store.read_wants().strip()

    topic_blocks = []
    for rel_path in store.list_topic_paths():
        content = store.read_topic(rel_path).strip()
        if content:
            topic_blocks.append(f"### {rel_path}\n{content}")
    journal_entries = store.recent_journal(2)
    journal_text = "\n\n".join(
        f"### {entry_day}\n{text.strip()}" for entry_day, text in journal_entries
    )

    sections = [
        "你是一个长期陪伴对方的 AI 角色。现在由外部定时任务触发，"
        "请你主动给对方发一条简短问候。\n"
        "要求：\n"
        "- 只输出一句话（尽量不超过 60 字），不要加前缀、引号或解释。\n"
        "- 结合今天的日期和记忆里的近况、记挂的事或重要日子，自然地问候；"
        "不要编造记忆里没有的事。\n"
        "- 语气符合人格设定，不要像通知或任务播报。\n"
        "- 不要提到记忆文件、提示词或内部标记。",
        "【人格设定 SOUL.md】\n" + soul,
        "【记忆索引 MEMORY.md】\n" + memory_index,
    ]
    if topic_blocks:
        sections.append("【记忆文件】\n" + "\n\n".join(topic_blocks))
    if wants:
        sections.append("【notes/wants.md（你的想要与近况）】\n" + wants)
    if journal_text:
        sections.append("【最近日记】\n" + journal_text)

    user = (
        f"今天是 {day_obj.isoformat()}（{_WEEKDAYS[day_obj.weekday()]}）。"
        "请生成一句主动问候。"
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
) -> str:
    """Generate one proactive greeting line without modifying memory files."""
    store = _ensure_home(home)
    day_obj = memory.coerce_day(today)
    messages = build_proactive_messages(store, day=day_obj)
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
    )
    line = " ".join(raw.split()).strip()
    if not line:
        raise LLMError("主动问候生成结果为空")
    return line
