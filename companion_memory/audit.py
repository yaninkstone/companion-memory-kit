"""Read-only integrity audit for a companion memory home.

Checks ``MEMORY.md``, ``memory/*.md``, ``notes/*.md`` and ``journal/*.md``
without modifying anything: missing required files, duplicate or undated index
lines, broken or unsafe file pointers, empty or oversized files, orphan topic
files and badly named journal files. Only the standard library is used.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from . import i18n, memory

_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_INDEX_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?!\d)")
_POINTER_RE = re.compile(
    r'''(?<![A-Za-z0-9_./-])((?:memory|notes|journal)/[^\s<>"'`()\[\]{}，。、；：（）【】]+(?i:\.md))'''
)
_JOURNAL_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")

_MAX_INDEX_LINES = 60
_MAX_SNIPPET = 80


@dataclass(frozen=True)
class AuditIssue:
    """One finding reported by :func:`audit_home`."""

    severity: str  # "error" or "warning"
    code: str
    path: str
    line: int | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "file": self.path,
            "line": self.line,
            "message": self.message,
        }


@dataclass
class AuditResult:
    """Aggregate result of auditing one memory home."""

    home: str
    files_scanned: int = 0
    issues: list[AuditIssue] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "warning")


def _snippet(text: str, limit: int = _MAX_SNIPPET) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _read_lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.splitlines()


def _md_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files: list[Path] = []
    for entry in sorted(directory.iterdir(), key=lambda item: item.name):
        if (
            entry.is_file()
            and not entry.is_symlink()
            and entry.suffix.lower() == ".md"
        ):
            files.append(entry)
    return files


def audit_home(
    home: memory.BotHome, *, lang: str | None = None
) -> AuditResult:
    """Audit ``home`` and return its issues. Never writes to disk."""
    lang = i18n.resolve_lang(lang)
    root = Path(home.root)
    root_resolved = root.resolve()
    result = AuditResult(home=str(root_resolved))

    def T(key: str, **kwargs: object) -> str:
        return i18n.t(lang, key, **kwargs)

    def add(
        severity: str,
        code: str,
        path: str,
        line: int | None,
        message: str,
    ) -> None:
        result.issues.append(
            AuditIssue(
                severity=severity,
                code=code,
                path=path,
                line=line,
                message=message,
            )
        )

    def check_pointer(token: str, rel_path: str, lineno: int) -> None:
        pure = PurePosixPath(token)
        if pure.is_absolute() or ".." in pure.parts:
            add(
                "error",
                "unsafe-pointer",
                rel_path,
                lineno,
                T("audit_unsafe_pointer", target=token),
            )
            return
        target = root.joinpath(*pure.parts)
        try:
            inside = target.resolve().is_relative_to(root_resolved)
        except OSError:
            inside = False
        if not inside:
            add(
                "error",
                "unsafe-pointer",
                rel_path,
                lineno,
                T("audit_unsafe_pointer", target=token),
            )
            return
        if not target.is_file():
            add(
                "error",
                "broken-pointer",
                rel_path,
                lineno,
                T("audit_broken_pointer", target=token),
            )

    def scan_pointer_line(rel_path: str, lineno: int, text: str) -> None:
        for match in _POINTER_RE.finditer(text):
            check_pointer(match.group(1), rel_path, lineno)

    # -- required files ---------------------------------------------------
    for name in (memory.SOUL_FILE, memory.MEMORY_INDEX):
        if (root / name).is_file():
            result.files_scanned += 1
        else:
            add(
                "error",
                "missing-file",
                name,
                None,
                T("audit_missing_file", file=name),
            )

    topics = _md_files(root / memory.TOPIC_DIR)
    notes = _md_files(root / memory.NOTES_DIR)
    journals = _md_files(root / memory.JOURNAL_DIR)
    result.files_scanned += len(topics) + len(notes) + len(journals)

    # -- index checks -----------------------------------------------------
    referenced_topics: set[str] = set()
    index_path = root / memory.MEMORY_INDEX
    if index_path.is_file():
        index_lines = _read_lines(index_path)
        seen_lines: dict[str, int] = {}
        bullet_count = 0
        for lineno, text in enumerate(index_lines, 1):
            for match in _POINTER_RE.finditer(text):
                referenced_topics.add(match.group(1).casefold())
            scan_pointer_line(memory.MEMORY_INDEX, lineno, text)
            bullet = _BULLET_RE.match(text)
            if not bullet:
                continue
            bullet_count += 1
            content = bullet.group(1).strip()
            if "YYYY-MM-DD" not in content and not _INDEX_DATE_RE.match(
                content
            ):
                add(
                    "warning",
                    "undated-index-line",
                    memory.MEMORY_INDEX,
                    lineno,
                    T("audit_undated_index"),
                )
            normalized = " ".join(content.split()).casefold()
            if normalized in seen_lines:
                add(
                    "error",
                    "duplicate-index-line",
                    memory.MEMORY_INDEX,
                    lineno,
                    T(
                        "audit_duplicate_index",
                        text=_snippet(content),
                        first=seen_lines[normalized],
                    ),
                )
            else:
                seen_lines[normalized] = lineno
        if bullet_count > _MAX_INDEX_LINES:
            add(
                "warning",
                "index-too-long",
                memory.MEMORY_INDEX,
                None,
                T(
                    "audit_index_too_long",
                    count=bullet_count,
                    max=_MAX_INDEX_LINES,
                ),
            )

    # -- topic / notes / journal files ------------------------------------
    for path, rel in (
        *((p, f"{memory.TOPIC_DIR}/{p.name}") for p in topics),
        *((p, f"{memory.NOTES_DIR}/{p.name}") for p in notes),
        *((p, f"{memory.JOURNAL_DIR}/{p.name}") for p in journals),
    ):
        text = path.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            add("warning", "empty-file", rel, None, T("audit_empty_file"))
        if len(text) > memory.MAX_FILE_CHARS:
            add(
                "warning",
                "oversized-file",
                rel,
                None,
                T(
                    "audit_oversized_file",
                    chars=len(text),
                    max=memory.MAX_FILE_CHARS,
                ),
            )
        if rel.startswith(f"{memory.JOURNAL_DIR}/") and not _JOURNAL_NAME_RE.match(
            path.name
        ):
            add(
                "warning",
                "bad-journal-name",
                rel,
                None,
                T("audit_bad_journal_name"),
            )

    # -- orphan topics ----------------------------------------------------
    for path in topics:
        rel = f"{memory.TOPIC_DIR}/{path.name}"
        if rel.casefold() not in referenced_topics:
            add(
                "warning",
                "orphan-topic",
                rel,
                None,
                T("audit_orphan_topic"),
            )

    result.issues.sort(
        key=lambda issue: (
            issue.path,
            issue.line if issue.line is not None else -1,
            issue.code,
        )
    )
    return result


def format_report(result: AuditResult, lang: str | None = None) -> str:
    """Render a human-readable report (Chinese or English)."""
    lang = i18n.resolve_lang(lang)
    lines = [i18n.t(lang, "audit_header", home=result.home)]
    for issue in result.issues:
        label = i18n.t(lang, "audit_severity_" + issue.severity)
        where = issue.path or "."
        if issue.line is not None:
            where = f"{where}:{issue.line}"
        lines.append(
            i18n.t(
                lang,
                "audit_line",
                label=label,
                code=issue.code,
                where=where,
                message=issue.message,
            )
        )
    if result.issues:
        lines.append(
            i18n.t(
                lang,
                "audit_summary",
                errors=result.errors,
                warnings=result.warnings,
                files=result.files_scanned,
            )
        )
    else:
        lines.append(
            i18n.t(lang, "audit_clean", files=result.files_scanned)
        )
    return "\n".join(lines)


def result_to_json(result: AuditResult) -> str:
    """Render a machine-readable JSON report."""
    payload = {
        "home": result.home,
        "files_scanned": result.files_scanned,
        "errors": result.errors,
        "warnings": result.warnings,
        "issues": [issue.to_dict() for issue in result.issues],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
