"""CLI entry point: ``python -m companion_memory [serve|chat|consolidate|proactive|forget|audit]``."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from . import __version__, audit, chat, forget, i18n, memory, proactive
from .llm import LLMError
from .server import ServerState, serve


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _find_lang_arg(argv: Sequence[str]) -> str | None:
    """Pre-scan argv for ``--lang`` so help and errors use the right language."""
    found: str | None = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--lang":
            if index + 1 < len(argv):
                value = argv[index + 1]
                if not value.startswith("-"):
                    found = value
                    index += 2
                    continue
        elif token.startswith("--lang="):
            found = token.split("=", 1)[1]
        index += 1
    return found


def build_parser(lang: str | None = None) -> argparse.ArgumentParser:
    lang = i18n.resolve_lang(lang)

    def T(key: str, **kwargs: object) -> str:
        return i18n.t(lang, key, **kwargs)

    parser = argparse.ArgumentParser(
        prog="python -m companion_memory",
        description=T("cli_description"),
        epilog=T("cli_epilog"),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument("--lang", default=None, help=T("cli_lang_help"))
    parser.add_argument(
        "--home",
        default=None,
        help=T("cli_home_help"),
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help=T("cli_mock_help"),
    )
    parser.add_argument(
        "--date", default=None, help=T("cli_date_help")
    )
    parser.add_argument("--host", default="127.0.0.1", help=T("cli_host_help"))
    parser.add_argument("--port", type=int, default=8000, help=T("cli_port_help"))
    parser.add_argument(
        "--consolidate-every",
        type=int,
        default=chat.DEFAULT_CONSOLIDATE_EVERY,
        help=T("cli_consolidate_every_help"),
    )

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add_shared(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--lang",
            default=argparse.SUPPRESS,
            help=T("cli_lang_help"),
        )
        subparser.add_argument(
            "--home", default=argparse.SUPPRESS, help=T("cli_shared_home_help")
        )
        subparser.add_argument(
            "--mock",
            action="store_true",
            default=argparse.SUPPRESS,
            help=T("cli_shared_mock_help"),
        )
        subparser.add_argument(
            "--date",
            default=argparse.SUPPRESS,
            help=T("cli_shared_date_help"),
        )

    serve_parser = sub.add_parser(
        "serve", aliases=["web"], help=T("cli_serve_help")
    )
    add_shared(serve_parser)
    serve_parser.add_argument(
        "--host",
        default=argparse.SUPPRESS,
        help=T("cli_serve_host_help"),
    )
    serve_parser.add_argument(
        "--port", type=int, default=argparse.SUPPRESS, help=T("cli_serve_port_help")
    )
    serve_parser.add_argument(
        "--consolidate-every",
        type=int,
        default=argparse.SUPPRESS,
        help=T("cli_consolidate_every_help"),
    )

    chat_parser = sub.add_parser("chat", help=T("cli_chat_help"))
    add_shared(chat_parser)
    chat_parser.add_argument(
        "--message", "-m", default=None, help=T("cli_message_help")
    )
    chat_parser.add_argument(
        "--consolidate-every",
        type=int,
        default=argparse.SUPPRESS,
        help=T("cli_consolidate_every_help"),
    )
    chat_parser.add_argument(
        "--recent-limit",
        type=int,
        default=chat.DEFAULT_RECENT_MESSAGES,
        help=T("cli_chat_recent_limit_help"),
    )
    chat_parser.add_argument(
        "--max-topics",
        type=int,
        default=chat.DEFAULT_MAX_TOPICS,
        help=T("cli_chat_max_topics_help"),
    )

    consolidate_parser = sub.add_parser(
        "consolidate", help=T("cli_consolidate_help")
    )
    add_shared(consolidate_parser)
    consolidate_parser.add_argument(
        "--recent-limit",
        type=int,
        default=chat.DEFAULT_RECENT_MESSAGES,
        help=T("cli_consolidate_recent_limit_help"),
    )

    proactive_parser = sub.add_parser(
        "proactive", help=T("cli_proactive_help")
    )
    add_shared(proactive_parser)

    forget_parser = sub.add_parser("forget", help=T("cli_forget_help"))
    add_shared(forget_parser)
    forget_parser.add_argument("query", help=T("cli_forget_query_help"))
    forget_parser.add_argument(
        "--yes", action="store_true", help=T("cli_forget_yes_help")
    )

    audit_parser = sub.add_parser("audit", help=T("cli_audit_help"))
    add_shared(audit_parser)
    audit_parser.add_argument(
        "--json",
        action="store_true",
        help=T("cli_audit_json_help"),
    )
    audit_parser.add_argument(
        "--strict",
        action="store_true",
        help=T("cli_audit_strict_help"),
    )

    return parser


def _resolve_home(
    args: argparse.Namespace, lang: str
) -> memory.BotHome | None:
    raw = (
        getattr(args, "home", None)
        or os.environ.get("COMPANION_HOME")
        or "bot_home"
    )
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    if not path.is_dir():
        print(
            i18n.t(lang, "cli_home_missing", path=path),
            file=sys.stderr,
        )
        return None
    return memory.BotHome(path)


def _parse_day(args: argparse.Namespace, lang: str) -> date:
    raw = getattr(args, "date", None)
    if not raw:
        return date.today()
    try:
        return memory.coerce_day(raw)
    except ValueError as exc:
        raise ValueError(
            i18n.t(lang, "cli_bad_date", raw=raw)
        ) from exc


def _print_applied(applied: memory.ApplyResult, lang: str) -> None:
    if applied.index_lines_added:
        print(i18n.t(lang, "cli_applied_index_header"))
        for line in applied.index_lines_added:
            print("  " + line)
    if applied.files_written:
        print(
            i18n.t(
                lang,
                "cli_applied_files",
                files=", ".join(applied.files_written),
            )
        )
    if applied.journal_file:
        print(
            i18n.t(
                lang, "cli_applied_journal", file=applied.journal_file
            )
        )
        if applied.journal_line:
            print("  - " + applied.journal_line)


def _cmd_serve(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    state = ServerState(
        home=home,
        mock=bool(getattr(args, "mock", False)),
        consolidate_every=int(getattr(args, "consolidate_every", chat.DEFAULT_CONSOLIDATE_EVERY)),
        lang=lang,
    )
    host = getattr(args, "host", "127.0.0.1")
    port = int(getattr(args, "port", 8000))
    if not 0 <= port <= 65535:
        print(
            i18n.t(lang, "cli_bad_port", port=port), file=sys.stderr
        )
        return 2
    try:
        serve(state, host=host, port=port)
    except OSError as exc:
        print(
            i18n.t(lang, "cli_server_start_failed", exc=exc),
            file=sys.stderr,
        )
        return 1
    return 0


def _cmd_chat(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    try:
        today = _parse_day(args, lang)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    mock = bool(getattr(args, "mock", False))
    every = int(getattr(args, "consolidate_every", chat.DEFAULT_CONSOLIDATE_EVERY))
    recent_limit = int(getattr(args, "recent_limit", chat.DEFAULT_RECENT_MESSAGES))
    max_topics = int(getattr(args, "max_topics", chat.DEFAULT_MAX_TOPICS))

    if args.message is not None:
        try:
            result = chat.run_turn(
                home,
                args.message,
                mock=mock,
                consolidate_every=every,
                recent_limit=recent_limit,
                max_topics=max_topics,
                today=today,
                lang=lang,
            )
        except (LLMError, ValueError) as exc:
            print(
                i18n.t(lang, "cli_error", error=exc), file=sys.stderr
            )
            return 1
        print(result.reply)
        if result.consolidated:
            print(i18n.t(lang, "cli_auto_consolidated"))
        elif result.consolidation_error:
            print(
                i18n.t(
                    lang,
                    "cli_consolidation_failed",
                    error=result.consolidation_error,
                ),
                file=sys.stderr,
            )
        return 0

    name = memory.character_name(home, lang=lang)
    print(
        i18n.t(
            lang,
            "cli_chat_banner",
            name=name,
            mock=mock,
            every=every,
        )
    )
    while True:
        try:
            line = input(i18n.t(lang, "cli_input_prompt"))
        except (EOFError, KeyboardInterrupt):
            print()
            break
        text = line.strip()
        if not text:
            continue
        if text.lower() in ("exit", "quit", "退出"):
            break
        try:
            result = chat.run_turn(
                home,
                text,
                mock=mock,
                consolidate_every=every,
                recent_limit=recent_limit,
                max_topics=max_topics,
                today=today,
                lang=lang,
            )
        except (LLMError, ValueError) as exc:
            print(
                i18n.t(lang, "cli_error", error=exc), file=sys.stderr
            )
            continue
        print(f"{name}> {result.reply}")
        if result.consolidated:
            print(i18n.t(lang, "cli_auto_consolidated"))
        elif result.consolidation_error:
            print(
                i18n.t(
                    lang,
                    "cli_consolidation_failed",
                    error=result.consolidation_error,
                ),
                file=sys.stderr,
            )
    return 0


def _cmd_consolidate(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    try:
        today = _parse_day(args, lang)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        applied = chat.consolidate_and_reset(
            home,
            mock=bool(getattr(args, "mock", False)),
            today=today,
            recent_limit=int(
                getattr(args, "recent_limit", chat.DEFAULT_RECENT_MESSAGES)
            ),
            lang=lang,
        )
    except (memory.ConsolidationError, LLMError, ValueError) as exc:
        print(
            i18n.t(lang, "cli_consolidate_failed", error=exc),
            file=sys.stderr,
        )
        return 1
    _print_applied(applied, lang)
    return 0


def _cmd_proactive(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    try:
        today = _parse_day(args, lang)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        greeting = proactive.generate_proactive(
            home,
            mock=bool(getattr(args, "mock", False)),
            today=today,
            lang=lang,
        )
    except (LLMError, ValueError) as exc:
        print(
            i18n.t(lang, "cli_proactive_failed", error=exc),
            file=sys.stderr,
        )
        return 1
    print(greeting)
    return 0


def _cmd_forget(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    return forget.run_forget(
        home,
        args.query,
        apply=bool(getattr(args, "yes", False)),
        lang=lang,
    )


def _cmd_audit(args: argparse.Namespace, lang: str) -> int:
    home = _resolve_home(args, lang)
    if home is None:
        return 2
    result = audit.audit_home(home, lang=lang)
    if bool(getattr(args, "json", False)):
        print(audit.result_to_json(result))
    else:
        print(audit.format_report(result, lang))
    if result.errors:
        return 1
    if bool(getattr(args, "strict", False)) and result.warnings:
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        lang = i18n.resolve_lang(_find_lang_arg(raw_argv))
    except i18n.InvalidLanguageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    parser = build_parser(lang)
    args = parser.parse_args(raw_argv)
    lang = i18n.resolve_lang(getattr(args, "lang", None))
    args.lang = lang
    command = args.command or "serve"
    if command in ("serve", "web"):
        return _cmd_serve(args, lang)
    if command == "chat":
        return _cmd_chat(args, lang)
    if command == "consolidate":
        return _cmd_consolidate(args, lang)
    if command == "proactive":
        return _cmd_proactive(args, lang)
    if command == "forget":
        return _cmd_forget(args, lang)
    if command == "audit":
        return _cmd_audit(args, lang)
    parser.error(i18n.t(lang, "cli_unknown_command", command=command))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
