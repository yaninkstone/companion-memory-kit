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

from . import i18n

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
    def _read(self, path: Path, *, errors: str = "replace") -> str:
        return _read_text(path, errors=errors)

    def read_soul(self) -> str:
        return self._read(self.root / SOUL_FILE)

    def read_memory_index(self) -> str:
        return self._read(self.root / MEMORY_INDEX)

    def read_wants(self) -> str:
        return self._read(self.root / WANTS_FILE)

    def read_rel(self, rel_path: str, *, lang: str | None = None) -> str:
        """Read any file inside the bot home (for display and topic lookup)."""
        target = _resolve_read_path(self.root, rel_path, lang=lang)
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

    def read_topic(self, rel_path: str, *, lang: str | None = None) -> str:
        return self.read_rel(rel_path, lang=lang)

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
                line = line.strip().lstrip("\ufeff")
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
            data = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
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
    def write_file(
        self,
        rel_path: str,
        content: str,
        *,
        mode: str = "replace",
        lang: str | None = None,
    ) -> Path:
        """Write a file only if its path is in the memory whitelist.

        ``mode`` is ``"replace"`` or ``"append"``. SOUL.md and anything outside
        MEMORY.md / memory/*.md / notes/*.md / journal/YYYY-MM-DD.md are rejected.
        """
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        if mode not in ("replace", "append"):
            raise ValueError("mode must be 'replace' or 'append'")
        path = validate_write_path(self.root, rel_path, lang=lang)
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
            existing = _read_text(path, errors="surrogateescape")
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
            _write_text(path, existing + addition, errors="surrogateescape")
        return path

    def append_memory_index(
        self, lines: Iterable[str], *, lang: str | None = None
    ) -> list[str]:
        """Append new one-line facts to MEMORY.md, skipping exact duplicates."""
        lang = i18n.resolve_lang(lang)
        existing = self._read(self.root / MEMORY_INDEX, errors="surrogateescape")
        existing_lines = {line.rstrip() for line in existing.splitlines()}
        added: list[str] = []
        for raw in lines:
            line = _normalize_index_line(raw, lang=lang)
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
        _write_text(path, text, errors="surrogateescape")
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
        existing = _read_text(path, errors="surrogateescape")
        if not existing.strip():
            existing = f"# {day_obj.isoformat()}\n\n"
        elif not existing.lstrip().startswith("# "):
            existing = f"# {day_obj.isoformat()}\n\n" + existing.lstrip("\n")
        if not existing.endswith("\n"):
            existing += "\n"
        _write_text(
            path,
            existing + "\n".join(lines) + "\n",
            errors="surrogateescape",
        )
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


def _read_text(path: Path, *, errors: str = "replace") -> str:
    try:
        with path.open("r", encoding="utf-8-sig", errors=errors) as handle:
            return handle.read().replace("\r\n", "\n").replace("\r", "\n")
    except FileNotFoundError:
        return ""
    except OSError:
        return ""


def _write_text(path: Path, text: str, *, errors: str = "strict") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n", errors=errors) as handle:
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


def _classify_parts(
    parts: tuple[str, ...], *, allow_memory_index: bool, lang: str
) -> str:
    if parts == (MEMORY_INDEX,):
        if not allow_memory_index:
            raise PathNotAllowed(i18n.t(lang, "memory_files_memory_index"))
        return "index"
    if len(parts) == 2 and parts[0] in ALLOWED_DIRS:
        name = parts[1]
        if not _is_safe_name(name):
            raise PathNotAllowed(i18n.t(lang, "memory_bad_filename", name=name))
        if parts[0] == JOURNAL_DIR and not _is_valid_journal_name(name):
            raise PathNotAllowed(
                i18n.t(lang, "memory_bad_journal_filename", name=name)
            )
        return parts[0]
    allowed = i18n.t(lang, "memory_allowed_paths")
    raise PathNotAllowed(
        i18n.t(
            lang,
            "memory_path_not_allowed",
            path="/".join(parts),
            allowed=allowed,
        )
    )


def validate_write_path(
    root: str | os.PathLike[str] | BotHome,
    rel_path: str,
    *,
    allow_memory_index: bool = True,
    lang: str | None = None,
) -> Path:
    """Validate a whitelisted write path and return its resolved absolute path.

    Rules: relative POSIX path only; no traversal, absolute paths, backslashes,
    symlinks, or files outside MEMORY.md / memory/*.md / notes/*.md /
    journal/YYYY-MM-DD.md. SOUL.md and conversation/journal outside whitelist
    are never writable through this function.
    """
    lang = i18n.resolve_lang(lang)
    if isinstance(root, BotHome):
        root_path = root.root
    else:
        root_path = Path(root)
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise PathNotAllowed(i18n.t(lang, "memory_write_path_nonempty"))
    raw = rel_path.strip()
    if "\\" in raw or "\x00" in raw:
        raise PathNotAllowed(i18n.t(lang, "memory_write_path_slash"))
    raw_parts = raw.split("/")
    if any(part in ("", ".", "..") for part in raw_parts):
        raise PathNotAllowed(i18n.t(lang, "memory_write_path_segments"))
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise PathNotAllowed(i18n.t(lang, "memory_write_path_absolute"))
    parts = tuple(pure.parts)
    _classify_parts(
        parts, allow_memory_index=allow_memory_index, lang=lang
    )
    root_resolved = root_path.resolve()
    candidate = root_resolved.joinpath(*parts)
    resolved = candidate.resolve()
    try:
        rel_resolved = resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise PathNotAllowed(
            i18n.t(lang, "memory_write_path_outside")
        ) from exc
    if tuple(rel_resolved.parts) != parts:
        raise PathNotAllowed(i18n.t(lang, "memory_write_path_symlink"))
    return resolved


def _resolve_read_path(
    root: Path, rel_path: str, *, lang: str | None = None
) -> Path:
    lang = i18n.resolve_lang(lang)
    if not isinstance(rel_path, str) or not rel_path.strip():
        return root.resolve()
    raw = rel_path.strip().replace("\\", "/")
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(
            i18n.t(lang, "memory_read_path_unsafe", path=rel_path)
        )
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise ValueError(
            i18n.t(lang, "memory_read_path_absolute", path=rel_path)
        )
    root_resolved = root.resolve()
    target = root_resolved.joinpath(*parts).resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(
            i18n.t(lang, "memory_read_path_outside", path=rel_path)
        )
    return target


def _normalize_index_line(raw: Any, *, lang: str) -> str:
    if not isinstance(raw, str):
        raise ConsolidationError(
            i18n.t(lang, "memory_index_item_not_string")
        )
    text = _normalize_newlines(raw).strip()
    if "\n" in text:
        raise ConsolidationError(i18n.t(lang, "memory_index_single_line"))
    if not text:
        raise ConsolidationError(i18n.t(lang, "memory_index_empty_line"))
    if text[0] in ("-", "*"):
        text = text[1:].strip()
    if not text:
        raise ConsolidationError(i18n.t(lang, "memory_index_bullet_only"))
    line = f"- {text}"
    if len(line) > MAX_LINE_LENGTH:
        raise ConsolidationError(
            i18n.t(lang, "memory_index_too_long", max=MAX_LINE_LENGTH)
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
    root: str | os.PathLike[str] | BotHome,
    data: Any,
    *,
    lang: str | None = None,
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
    lang = i18n.resolve_lang(lang)
    root_path = root.root if isinstance(root, BotHome) else Path(root)
    if not isinstance(data, dict):
        raise ConsolidationError(i18n.t(lang, "memory_result_not_object"))
    unknown = set(data) - _ALLOWED_TOP_LEVEL_KEYS
    if unknown:
        raise ConsolidationError(
            i18n.t(
                lang,
                "memory_unknown_fields",
                fields=", ".join(sorted(str(key) for key in unknown)),
            )
        )

    raw_lines = data.get("memory_index_lines", [])
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list):
        raise ConsolidationError(i18n.t(lang, "memory_index_not_list"))
    if len(raw_lines) > MAX_INDEX_LINES:
        raise ConsolidationError(
            i18n.t(lang, "memory_index_too_many", max=MAX_INDEX_LINES)
        )
    index_lines: list[str] = []
    seen: set[str] = set()
    for raw in raw_lines:
        line = _normalize_index_line(raw, lang=lang)
        if line not in seen:
            seen.add(line)
            index_lines.append(line)

    raw_files = data.get("files", [])
    if raw_files is None:
        raw_files = []
    if not isinstance(raw_files, list):
        raise ConsolidationError(i18n.t(lang, "memory_files_not_list"))
    if len(raw_files) > MAX_FILES_PER_CONSOLIDATION:
        raise ConsolidationError(
            i18n.t(
                lang,
                "memory_files_too_many",
                max=MAX_FILES_PER_CONSOLIDATION,
            )
        )
    files: list[FileWrite] = []
    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            raise ConsolidationError(
                i18n.t(lang, "memory_file_item_not_object", index=index)
            )
        unknown_item = set(item) - _ALLOWED_FILE_KEYS
        if unknown_item:
            raise ConsolidationError(
                i18n.t(
                    lang,
                    "memory_file_unknown_fields",
                    index=index,
                    fields=", ".join(
                        sorted(str(key) for key in unknown_item)
                    ),
                )
            )
        if "path" not in item or "content" not in item:
            raise ConsolidationError(
                i18n.t(
                    lang, "memory_file_missing_path_content", index=index
                )
            )
        raw_path = item["path"]
        if not isinstance(raw_path, str):
            raise ConsolidationError(
                i18n.t(lang, "memory_file_path_not_string", index=index)
            )
        try:
            validate_write_path(
                root_path, raw_path, allow_memory_index=False, lang=lang
            )
        except PathNotAllowed as exc:
            raise ConsolidationError(
                i18n.t(
                    lang,
                    "memory_file_path_invalid",
                    index=index,
                    error=exc,
                )
            ) from exc
        normalized_path = "/".join(PurePosixPath(raw_path.strip()).parts)
        mode = item.get("mode", "append")
        if mode not in ("append", "replace"):
            raise ConsolidationError(
                i18n.t(lang, "memory_file_bad_mode", index=index)
            )
        content = item["content"]
        if not isinstance(content, str):
            raise ConsolidationError(
                i18n.t(lang, "memory_file_content_not_string", index=index)
            )
        content = _normalize_newlines(content)
        if "\x00" in content:
            raise ConsolidationError(
                i18n.t(lang, "memory_file_content_nul", index=index)
            )
        if not content.strip():
            raise ConsolidationError(
                i18n.t(lang, "memory_file_content_empty", index=index)
            )
        if len(content) > MAX_FILE_CHARS:
            raise ConsolidationError(
                i18n.t(
                    lang,
                    "memory_file_content_too_long",
                    index=index,
                    max=MAX_FILE_CHARS,
                )
            )
        files.append(FileWrite(path=normalized_path, content=content, mode=mode))

    journal = data.get("journal")
    if journal is not None:
        if not isinstance(journal, str):
            raise ConsolidationError(
                i18n.t(lang, "memory_journal_not_string")
            )
        text = _normalize_newlines(journal).strip()
        if "\n" in text:
            raise ConsolidationError(
                i18n.t(lang, "memory_journal_single_line")
            )
        if len(text) > MAX_LINE_LENGTH:
            raise ConsolidationError(
                i18n.t(
                    lang, "memory_journal_too_long", max=MAX_LINE_LENGTH
                )
            )
        journal = text or None

    consolidation = Consolidation(
        index_lines=tuple(index_lines),
        files=tuple(files),
        journal=journal,
    )
    if consolidation.is_empty():
        raise ConsolidationError(i18n.t(lang, "memory_result_empty"))
    return consolidation


def apply_consolidation(
    root: BotHome | str | os.PathLike[str],
    data: Any,
    *,
    day: date | str | datetime | None = None,
    lang: str | None = None,
) -> ApplyResult:
    """Validate ``data`` first, then write whitelisted files and journal."""
    lang = i18n.resolve_lang(lang)
    store = root if isinstance(root, BotHome) else BotHome(root)
    consolidation = validate_consolidation(store, data, lang=lang)
    added = (
        store.append_memory_index(consolidation.index_lines, lang=lang)
        if consolidation.index_lines
        else []
    )
    written: list[str] = []
    for file_write in consolidation.files:
        store.write_file(
            file_write.path,
            file_write.content,
            mode=file_write.mode,
            lang=lang,
        )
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


def character_name(
    home: BotHome | str | os.PathLike[str], *, lang: str | None = None
) -> str:
    """Return the first Markdown H1 in SOUL.md, or a neutral fallback."""
    lang = i18n.resolve_lang(lang)
    store = home if isinstance(home, BotHome) else BotHome(home)
    for line in store.read_soul().splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            name = stripped[2:].strip()
            if name:
                return name
    return i18n.t(lang, "memory_character_fallback")
