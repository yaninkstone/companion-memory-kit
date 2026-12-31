"""Auditable forget: preview or remove a literal term across memory stores.

The memory protocol in SKILL.md / memory-rules.md promises that a forget request
cleans every store before confirming. This module makes that protocol runnable:
by default it only previews matches; ``apply=True`` (CLI ``--yes``) removes the
matching lines from ``MEMORY.md``, ``memory/*.md``, ``notes/*.md`` and
``journal/*.md``, then re-scans and reports residual matches.

``SOUL.md`` is never edited (persona changes are human-only) and
``conversation.jsonl`` is not edited in v1; both only produce warnings.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from . import i18n
from .memory import (
    JOURNAL_DIR,
    MEMORY_INDEX,
    NOTES_DIR,
    SOUL_FILE,
    TOPIC_DIR,
    BotHome,
)

PREVIEW_WIDTH = 120


@dataclass(frozen=True)
class ForgetMatch:
    rel_path: str
    line_no: int
    line: str


@dataclass(frozen=True)
class ForgetWarning:
    store: str
    count: int


def _store_paths(home: BotHome) -> list[tuple[str, Path]]:
    """Existing files in the four editable memory stores, deterministic order."""
    root = home.root.resolve()
    result: list[tuple[str, Path]] = []
    index_path = root / MEMORY_INDEX
    if index_path.is_file() and not index_path.is_symlink():
        result.append((MEMORY_INDEX, index_path))
    for directory_name in (TOPIC_DIR, NOTES_DIR, JOURNAL_DIR):
        directory = root / directory_name
        if directory.is_symlink() or not directory.is_dir():
            continue
        try:
            directory.resolve().relative_to(root)
        except ValueError:
            continue
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if (
                entry.is_file()
                and not entry.is_symlink()
                and entry.name.lower().endswith(".md")
            ):
                result.append((f"{directory_name}/{entry.name}", entry))
    return result


def _read_raw_lines(path: Path) -> list[str]:
    # surrogateescape preserves any non-UTF-8 bytes on untouched lines when
    # ``--yes`` rewrites a file (the editor may have saved it in a legacy
    # encoding such as GBK or UTF-16); never corrupt those bytes silently.
    with path.open(
        "r", encoding="utf-8", errors="surrogateescape", newline=""
    ) as handle:
        return handle.read().splitlines(keepends=True)


def _line_text(line: str) -> str:
    return line.rstrip("\r\n")


def _matches(line: str, needle: str) -> bool:
    return needle in _line_text(line).casefold()


def _scan_store(
    rel_path: str, path: Path, needle: str
) -> list[ForgetMatch]:
    matches: list[ForgetMatch] = []
    for number, line in enumerate(_read_raw_lines(path), start=1):
        if _matches(line, needle):
            matches.append(ForgetMatch(rel_path, number, _line_text(line)))
    return matches


def _scan_soul(home: BotHome, needle: str) -> int:
    path = home.root / SOUL_FILE
    if not path.is_file() or path.is_symlink():
        return 0
    return sum(1 for line in _read_raw_lines(path) if _matches(line, needle))


def _scan_conversation(home: BotHome, needle: str) -> int:
    path = home.conversation_path
    if not path.is_file() or path.is_symlink():
        return 0
    count = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            raw = raw.strip()
            if not raw:
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            content = record.get("content")
            if isinstance(content, str) and needle in content.casefold():
                count += 1
    return count


def _warnings(home: BotHome, needle: str) -> list[ForgetWarning]:
    warnings: list[ForgetWarning] = []
    soul_count = _scan_soul(home, needle)
    if soul_count:
        warnings.append(ForgetWarning(SOUL_FILE, soul_count))
    conversation_count = _scan_conversation(home, needle)
    if conversation_count:
        warnings.append(ForgetWarning("conversation.jsonl", conversation_count))
    return warnings


def _shorten(text: str, width: int = PREVIEW_WIDTH) -> str:
    if len(text) <= width:
        return text
    return text[: width - 1] + "…"


def _print_matches(lang: str, matches: list[ForgetMatch]) -> None:
    current: str | None = None
    for match in matches:
        if match.rel_path != current:
            current = match.rel_path
            print(i18n.t(lang, "forget_file_header", path=match.rel_path))
        print(
            "  "
            + i18n.t(
                lang,
                "forget_match_line",
                line_no=match.line_no,
                line=_shorten(match.line.strip()),
            )
        )


def _print_warnings(
    lang: str, warnings: list[ForgetWarning]
) -> None:
    for warning in warnings:
        if warning.store == SOUL_FILE:
            print(
                i18n.t(
                    lang,
                    "forget_soul_warning",
                    count=warning.count,
                )
            )
        else:
            print(
                i18n.t(
                    lang,
                    "forget_conversation_warning",
                    count=warning.count,
                )
            )


def run_forget(
    home: BotHome,
    query: str,
    *,
    apply: bool = False,
    lang: str | None = None,
) -> int:
    """Preview or apply a literal forget request; return the process exit code."""
    lang = i18n.resolve_lang(lang)
    term = query.strip() if isinstance(query, str) else ""
    if not term:
        print(i18n.t(lang, "forget_empty_query"), file=sys.stderr)
        return 2
    needle = term.casefold()

    matches: list[ForgetMatch] = []
    for rel_path, path in _store_paths(home):
        matches.extend(_scan_store(rel_path, path, needle))

    warnings = _warnings(home, needle)

    if not apply:
        if matches:
            _print_matches(lang, matches)
            files = len({m.rel_path for m in matches})
            print(
                i18n.t(
                    lang,
                    "forget_preview_summary",
                    lines=len(matches),
                    files=files,
                )
            )
        else:
            print(i18n.t(lang, "forget_no_matches", query=term))
        _print_warnings(lang, warnings)
        return 0

    if not matches:
        print(i18n.t(lang, "forget_no_matches", query=term))
        _print_warnings(lang, warnings)
        return 0

    removed_lines = 0
    changed_files = 0
    deleted_topics: list[str] = []
    for rel_path, path in _store_paths(home):
        raw_lines = _read_raw_lines(path)
        kept = [line for line in raw_lines if not _matches(line, needle)]
        removed_here = len(raw_lines) - len(kept)
        if removed_here == 0:
            continue
        removed_lines += removed_here
        changed_files += 1
        if rel_path.startswith(TOPIC_DIR + "/") and "".join(kept).strip() == "":
            path.unlink()
            deleted_topics.append(rel_path)
        else:
            with path.open(
                "w", encoding="utf-8", errors="surrogateescape", newline=""
            ) as handle:
                handle.write("".join(kept))

    residual: list[ForgetMatch] = []
    for rel_path, path in _store_paths(home):
        residual.extend(_scan_store(rel_path, path, needle))
    print(
        i18n.t(
            lang,
            "forget_removed_summary",
            lines=removed_lines,
            files=changed_files,
            residual=len(residual),
        )
    )
    for rel_path in deleted_topics:
        print(i18n.t(lang, "forget_deleted_topic", path=rel_path))
    _print_warnings(lang, warnings)
    if residual:
        _print_matches(lang, residual)
        return 1
    return 0
