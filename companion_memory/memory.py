"""File-based memory home: reading, whitelisted writes, and consolidation.

Layout under ``bot_home/``::

    SOUL.md                  persona / identity / boundaries (never written by consolidate)
    MEMORY.md                memory index, one fact per line
    memory/<topic>.md        topic details
    notes/<name>.md          optional notes (for example notes/wants.md)
    journal/YYYY-MM-DD.md    diary entries
    conversation.jsonl       runtime message log (written by chat)
    state.json               runtime turn counter (written by chat)

Only the standard library is used.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SOUL_FILE = "SOUL.md"
MEMORY_INDEX = "MEMORY.md"
TOPIC_DIR = "memory"
NOTES_DIR = "notes"
JOURNAL_DIR = "journal"
WANTS_FILE = "notes/wants.md"

ALLOWED_DIRS = (TOPIC_DIR, NOTES_DIR, JOURNAL_DIR)

MAX_LINE_LENGTH = 500
MAX_FILE_CHARS = 20_000
MAX_INDEX_LINES = 50
MAX_FILES_PER_CONSOLIDATION = 10

_JOURNAL_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_FORBIDDEN_NAME_CHARS = set('/\\:*?"<>|\x00\r\n\t')
_RESERVED_WINDOWS_STEMS = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


class PathNotAllowed(ValueError):
    """Raised when a write targets a path outside the memory whitelist."""


class ConsolidationError(ValueError):
    """Raised when a consolidation payload is malformed or unsafe."""


class BotHome:
    """Access to one ``bot_home`` directory."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)

    def __fspath__(self) -> str:
        return os.fspath(self.root)

    # -- reads -----------------------------------------------------------
    def _read(self, path: Path) -> str:
        return _read_text(path)

    def read_soul(self) -> str:
        return self._read(self.root / SOUL_FILE)

    def read_memory_index(self) -> str:
        return self._read(self.root / MEMORY_INDEX)

    def read_wants(self) -> str:
        return self._read(self.root / WANTS_FILE)

    def read_rel(self, rel_path: str) -> str:
        """Read any file inside the bot home (for display and topic lookup)."""
        target = _resolve_read_path(self.root, rel_path)
        return self._read(target)

    def list_topic_paths(self) -> list[str]:
        directory = self.root / TOPIC_DIR
        if not directory.is_dir():
            return []
        paths: list[str] = []
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if entry.is_file() and _is_safe_name(entry.name) and not entry.is_symlink():
                paths.append(f"{TOPIC_DIR}/{entry.name}")
        return paths

    def read_topic(self, rel_path: str) -> str:
        return self.read_rel(rel_path)

    def journal_path(self, day: date | str | datetime | None = None) -> Path:
        day_obj = coerce_day(day)
        return self.root / JOURNAL_DIR / f"{day_obj.isoformat()}.md"

    def read_journal(self, day: date | str | datetime | None = None) -> str:
        return self._read(self.journal_path(day))

    def recent_journal(self, limit: int = 2) -> list[tuple[str, str]]:
        """Return ``[(date_string, text), ...]`` newest first."""
        directory = self.root / JOURNAL_DIR
        if limit <= 0 or not directory.is_dir():
            return []
        entries: list[tuple[str, str]] = []
        for entry in directory.iterdir():
            if entry.is_file() and _is_valid_journal_name(entry.name):
                entries.append((entry.name[: -len(".md")], self._read(entry)))
        entries.sort(key=lambda item: item[0], reverse=True)
        return entries[:limit]

    # -- conversation log and state (runtime files) -----------------------
    @property
    def conversation_path(self) -> Path:
        return self.root / "conversation.jsonl"

    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    def append_conversation(
        self, role: str, content: str, *, ts: str | None = None
    ) -> None:
        if role not in ("user", "assistant"):
            raise ValueError("role must be 'user' or 'assistant'")
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        timestamp = ts or datetime.now(timezone.utc).isoformat(timespec="seconds")
        record = {"role": role, "content": content, "ts": timestamp}
        self.root.mkdir(parents=True, exist_ok=True)
        with self.conversation_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_recent_messages(self, limit: int = 20) -> list[dict[str, str]]:
        """Return the last ``limit`` well-formed user/assistant messages."""
        if limit <= 0 or not self.conversation_path.is_file():
            return []
        messages: list[dict[str, str]] = []
        with self.conversation_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (
                    isinstance(record, dict)
                    and record.get("role") in ("user", "assistant")
                    and isinstance(record.get("content"), str)
                ):
                    messages.append(
                        {"role": record["role"], "content": record["content"]}
                    )
        return messages[-limit:] if limit > 0 else []

    def load_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_state(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        _write_text(tmp, payload)
        tmp.replace(self.state_path)

    def turns_since_consolidate(self) -> int:
        value = self.load_state().get("turns_since_consolidate", 0)
        return value if isinstance(value, int) and value >= 0 else 0

    def set_turns_since_consolidate(self, value: int) -> None:
        state = self.load_state()
        state["turns_since_consolidate"] = max(0, int(value))
        self.save_state(state)

    def note_consolidated(self, when: datetime | None = None) -> None:
        state = self.load_state()
        state["turns_since_consolidate"] = 0
        state["last_consolidated_at"] = (
            when or datetime.now(timezone.utc)
        ).isoformat(timespec="seconds")
        self.save_state(state)

    # -- whitelisted writes ------------------------------------------------
    def write_file(self, rel_path: str, content: str, *, mode: str = "replace") -> Path:
        """Write a file only if its path is in the memory whitelist.

        ``mode`` is ``"replace"`` or ``"append"``. SOUL.md and anything outside
        MEMORY.md / memory/*.md / notes/*.md / journal/YYYY-MM-DD.md are rejected.
        """
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        if mode not in ("replace", "append"):
            raise ValueError("mode must be 'replace' or 'append'")
        path = validate_write_path(self.root, rel_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        normalized = _normalize_newlines(content)
        if mode == "replace":
            _write_text(
                path,
                normalized
                if not normalized or normalized.endswith("\n")
                else normalized + "\n",
            )
        else:
            existing = _read_text(path)
            if existing:
                if not existing.endswith("\n"):
                    existing += "\n"
                if not existing.endswith("\n\n"):
                    existing += "\n"
            addition = (
                normalized
                if not normalized or normalized.endswith("\n")
                else normalized + "\n"
            )
            _write_text(path, existing + addition)
        return path

    def append_memory_index(self, lines: Iterable[str]) -> list[str]:
        """Append new one-line facts to MEMORY.md, skipping exact duplicates."""
        existing = self.read_memory_index()
        existing_lines = {line.rstrip() for line in existing.splitlines()}
        added: list[str] = []
        for raw in lines:
            line = _normalize_index_line(raw)
            if line not in existing_lines:
                existing_lines.add(line)
                added.append(line)
        if not added:
            return []
        path = validate_write_path(self.root, MEMORY_INDEX)
        if not existing.strip():
            text = "# 记忆索引\n\n" + "\n".join(added) + "\n"
        else:
            text = existing
            if not text.endswith("\n"):
                text += "\n"
            text += "\n".join(added) + "\n"
        _write_text(path, text)
        return added

    def append_journal(
        self, day: date | str | datetime | None, entries: Iterable[str]
    ) -> str:
        """Append one-line entries to ``journal/YYYY-MM-DD.md``; return its rel path."""
        day_obj = coerce_day(day)
        lines: list[str] = []
        for raw in entries:
            text = _normalize_newlines(str(raw)).strip()
            if not text:
                continue
            if not text.startswith("- "):
                text = "- " + text
            lines.append(text)
        rel = f"{JOURNAL_DIR}/{day_obj.isoformat()}.md"
        if not lines:
            return rel
        path = validate_write_path(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_text(path)
        if not existing.strip():
            existing = f"# {day_obj.isoformat()}\n\n"
        elif not existing.lstrip().startswith("# "):
            existing = f"# {day_obj.isoformat()}\n\n" + existing.lstrip("\n")
        if not existing.endswith("\n"):
            existing += "\n"
        _write_text(path, existing + "\n".join(lines) + "\n")
        return rel


# -- small helpers ---------------------------------------------------------
def coerce_day(value: date | str | datetime | None = None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_text(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read().replace("\r\n", "\n").replace("\r", "\n")
    except FileNotFoundError:
        return ""
    except OSError:
        return ""


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _is_safe_name(name: str) -> bool:
    if not isinstance(name, str) or not name:
        return False
    if len(name) > 80 or name in (".", "..") or name.startswith("."):
        return False
    if not name.endswith(".md") or name == ".md":
        return False
    if any(char in _FORBIDDEN_NAME_CHARS for char in name):
        return False
    stem = name[: -len(".md")].lower()
    if stem in _RESERVED_WINDOWS_STEMS:
        return False
    return True


def _is_valid_journal_name(name: str) -> bool:
    if not _is_safe_name(name):
        return False
    match = _JOURNAL_NAME_RE.match(name)
    if not match:
        return False
    try:
        date.fromisoformat(match.group(1))
    except ValueError:
        return False
    return True


def _classify_parts(parts: tuple[str, ...], *, allow_memory_index: bool) -> str:
    if parts == (MEMORY_INDEX,):
        if not allow_memory_index:
            raise PathNotAllowed(
                "consolidate 的 files 不能直接写 MEMORY.md；请使用 memory_index_lines"
            )
        return "index"
    if len(parts) == 2 and parts[0] in ALLOWED_DIRS:
        name = parts[1]
        if not _is_safe_name(name):
            raise PathNotAllowed(f"文件名不合法: {name!r}")
        if parts[0] == JOURNAL_DIR and not _is_valid_journal_name(name):
            raise PathNotAllowed(
                f"journal 文件名必须是合法的 YYYY-MM-DD.md: {name!r}"
            )
        return parts[0]
    allowed = "MEMORY.md、memory/*.md、notes/*.md、journal/YYYY-MM-DD.md"
    raise PathNotAllowed(f"路径不在可写白名单内: {'/'.join(parts)!r}（只允许 {allowed}）")


def validate_write_path(
    root: str | os.PathLike[str] | BotHome,
    rel_path: str,
    *,
    allow_memory_index: bool = True,
) -> Path:
    """Validate a whitelisted write path and return its resolved absolute path.

    Rules: relative POSIX path only; no traversal, absolute paths, backslashes,
    symlinks, or files outside MEMORY.md / memory/*.md / notes/*.md /
    journal/YYYY-MM-DD.md. SOUL.md and conversation/journal outside whitelist
    are never writable through this function.
    """
    if isinstance(root, BotHome):
        root_path = root.root
    else:
        root_path = Path(root)
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise PathNotAllowed("写入路径必须是非空字符串")
    raw = rel_path.strip()
    if "\\" in raw or "\x00" in raw:
        raise PathNotAllowed("写入路径只能使用 / 分隔，且不能包含空字节")
    raw_parts = raw.split("/")
    if any(part in ("", ".", "..") for part in raw_parts):
        raise PathNotAllowed("写入路径不能包含空段、. 或 ..")
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise PathNotAllowed("不允许绝对路径")
    parts = tuple(pure.parts)
    _classify_parts(parts, allow_memory_index=allow_memory_index)
    root_resolved = root_path.resolve()
    candidate = root_resolved.joinpath(*parts)
    resolved = candidate.resolve()
    try:
        rel_resolved = resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise PathNotAllowed("路径解析后不在 bot_home 目录内") from exc
    if tuple(rel_resolved.parts) != parts:
        raise PathNotAllowed("可写路径不允许经过符号链接")
    return resolved


def _resolve_read_path(root: Path, rel_path: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return root.resolve()
    raw = rel_path.strip().replace("\\", "/")
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"不安全的读取路径: {rel_path!r}")
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise ValueError(f"不允许绝对路径: {rel_path!r}")
    root_resolved = root.resolve()
    target = root_resolved.joinpath(*parts).resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"读取路径不在 bot_home 内: {rel_path!r}")
    return target


def _normalize_index_line(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ConsolidationError("memory_index_lines 的每一项都必须是字符串")
    text = _normalize_newlines(raw).strip()
    if "\n" in text:
        raise ConsolidationError("memory_index_lines 每一项必须是单行文本")
    if not text:
        raise ConsolidationError("memory_index_lines 不能包含空行")
    if text[0] in ("-", "*"):
        text = text[1:].strip()
    if not text:
        raise ConsolidationError("memory_index_lines 不能只有列表符号")
    line = f"- {text}"
    if len(line) > MAX_LINE_LENGTH:
        raise ConsolidationError(
            f"memory_index_lines 每行不能超过 {MAX_LINE_LENGTH} 个字符"
        )
    return line


# -- consolidation validation / application --------------------------------
@dataclass(frozen=True)
class FileWrite:
    path: str
    content: str
    mode: str = "append"


@dataclass(frozen=True)
class Consolidation:
    index_lines: tuple[str, ...] = ()
    files: tuple[FileWrite, ...] = ()
    journal: str | None = None

    def is_empty(self) -> bool:
        return not self.index_lines and not self.files and not self.journal


@dataclass(frozen=True)
class ApplyResult:
    index_lines_added: tuple[str, ...] = ()
    files_written: tuple[str, ...] = ()
    journal_file: str | None = None
    journal_line: str | None = None


_ALLOWED_TOP_LEVEL_KEYS = {"memory_index_lines", "files", "journal"}
_ALLOWED_FILE_KEYS = {"path", "content", "mode"}


def validate_consolidation(
    root: str | os.PathLike[str] | BotHome, data: Any
) -> Consolidation:
    """Validate the JSON object returned by a consolidate LLM call.

    Expected shape::

        {
          "memory_index_lines": ["- fact (see memory/notes.md)"],
          "files": [{"path": "memory/notes.md", "mode": "append", "content": "..."}],
          "journal": "one-line diary entry"
        }

    Validation runs completely before any file is written.
    """
    root_path = root.root if isinstance(root, BotHome) else Path(root)
    if not isinstance(data, dict):
        raise ConsolidationError("consolidate 结果必须是一个 JSON 对象")
    unknown = set(data) - _ALLOWED_TOP_LEVEL_KEYS
    if unknown:
        raise ConsolidationError(
            "consolidate 结果包含不支持的字段: "
            + ", ".join(sorted(str(key) for key in unknown))
        )

    raw_lines = data.get("memory_index_lines", [])
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list):
        raise ConsolidationError("memory_index_lines 必须是数组")
    if len(raw_lines) > MAX_INDEX_LINES:
        raise ConsolidationError(
            f"memory_index_lines 一次最多 {MAX_INDEX_LINES} 行"
        )
    index_lines: list[str] = []
    seen: set[str] = set()
    for raw in raw_lines:
        line = _normalize_index_line(raw)
        if line not in seen:
            seen.add(line)
            index_lines.append(line)

    raw_files = data.get("files", [])
    if raw_files is None:
        raw_files = []
    if not isinstance(raw_files, list):
        raise ConsolidationError("files 必须是数组")
    if len(raw_files) > MAX_FILES_PER_CONSOLIDATION:
        raise ConsolidationError(
            f"files 一次最多 {MAX_FILES_PER_CONSOLIDATION} 项"
        )
    files: list[FileWrite] = []
    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            raise ConsolidationError(f"files[{index}] 必须是对象")
        unknown_item = set(item) - _ALLOWED_FILE_KEYS
        if unknown_item:
            raise ConsolidationError(
                f"files[{index}] 包含不支持的字段: "
                + ", ".join(sorted(str(key) for key in unknown_item))
            )
        if "path" not in item or "content" not in item:
            raise ConsolidationError(
                f"files[{index}] 必须同时包含 path 和 content"
            )
        raw_path = item["path"]
        if not isinstance(raw_path, str):
            raise ConsolidationError(f"files[{index}].path 必须是字符串")
        try:
            validate_write_path(root_path, raw_path, allow_memory_index=False)
        except PathNotAllowed as exc:
            raise ConsolidationError(f"files[{index}].path 不合法: {exc}") from exc
        normalized_path = "/".join(PurePosixPath(raw_path.strip()).parts)
        mode = item.get("mode", "append")
        if mode not in ("append", "replace"):
            raise ConsolidationError(
                f"files[{index}].mode 只能是 append 或 replace"
            )
        content = item["content"]
        if not isinstance(content, str):
            raise ConsolidationError(f"files[{index}].content 必须是字符串")
        content = _normalize_newlines(content)
        if "\x00" in content:
            raise ConsolidationError(f"files[{index}].content 不能包含空字节")
        if not content.strip():
            raise ConsolidationError(f"files[{index}].content 不能为空")
        if len(content) > MAX_FILE_CHARS:
            raise ConsolidationError(
                f"files[{index}].content 不能超过 {MAX_FILE_CHARS} 个字符"
            )
        files.append(FileWrite(path=normalized_path, content=content, mode=mode))

    journal = data.get("journal")
    if journal is not None:
        if not isinstance(journal, str):
            raise ConsolidationError("journal 必须是字符串")
        text = _normalize_newlines(journal).strip()
        if "\n" in text:
            raise ConsolidationError("journal 必须是一行文本")
        if len(text) > MAX_LINE_LENGTH:
            raise ConsolidationError(
                f"journal 不能超过 {MAX_LINE_LENGTH} 个字符"
            )
        journal = text or None

    consolidation = Consolidation(
        index_lines=tuple(index_lines),
        files=tuple(files),
        journal=journal,
    )
    if consolidation.is_empty():
        raise ConsolidationError("consolidate 结果为空，没有任何可写入的内容")
    return consolidation


def apply_consolidation(
    root: BotHome | str | os.PathLike[str],
    data: Any,
    *,
    day: date | str | datetime | None = None,
) -> ApplyResult:
    """Validate ``data`` first, then write whitelisted files and journal."""
    store = root if isinstance(root, BotHome) else BotHome(root)
    consolidation = validate_consolidation(store, data)
    added = (
        store.append_memory_index(consolidation.index_lines)
        if consolidation.index_lines
        else []
    )
    written: list[str] = []
    for file_write in consolidation.files:
        store.write_file(file_write.path, file_write.content, mode=file_write.mode)
        written.append(file_write.path)
    journal_file: str | None = None
    if consolidation.journal:
        journal_file = store.append_journal(
            coerce_day(day), [consolidation.journal]
        )
    return ApplyResult(
        index_lines_added=tuple(added),
        files_written=tuple(written),
        journal_file=journal_file,
        journal_line=consolidation.journal,
    )


# -- keyword memory selection ----------------------------------------------
def _keywords(text: str) -> set[str]:
    lowered = text.lower()
    tokens = set(re.findall(r"[a-z0-9_]{2,}", lowered))
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", text):
        if len(run) == 1:
            tokens.add(run)
        for index in range(len(run) - 1):
            tokens.add(run[index : index + 2])
    return tokens


def select_memory_topics(
    home: BotHome | str | os.PathLike[str],
    message: str,
    *,
    limit: int = 3,
) -> list[str]:
    """Pick 1-3 memory topic files by simple keyword overlap.

    Falls back to ``memory/notes.md`` (or the first topic) when nothing matches.
    """
    store = home if isinstance(home, BotHome) else BotHome(home)
    limit = max(1, min(int(limit), 3))
    topics = store.list_topic_paths()
    if not topics:
        return []
    tokens = _keywords(message or "")
    scored: list[tuple[int, str]] = []
    for rel_path in topics:
        stem = PurePosixPath(rel_path).stem
        haystack = (stem + "\n" + store.read_topic(rel_path)).lower()
        score = sum(1 for token in tokens if token in haystack)
        if score > 0:
            scored.append((score, rel_path))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = [rel_path for _, rel_path in scored[:limit]]
    if not chosen:
        fallback = f"{TOPIC_DIR}/notes.md"
        chosen = [fallback] if fallback in topics else [topics[0]]
    return chosen


def character_name(home: BotHome | str | os.PathLike[str]) -> str:
    """Return the first Markdown H1 in SOUL.md, or a neutral fallback."""
    store = home if isinstance(home, BotHome) else BotHome(home)
    for line in store.read_soul().splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            name = stripped[2:].strip()
            if name:
                return name
    return "陪伴者"
