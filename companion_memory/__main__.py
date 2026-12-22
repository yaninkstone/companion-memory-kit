"""CLI entry point: ``python -m companion_memory [serve|chat|consolidate|proactive]``."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from . import __version__, chat, memory, proactive
from .llm import LLMError
from .server import ServerState, serve


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m companion_memory",
        description="长记忆 AI 陪伴 bot 的最小参考实现（文件式记忆）。",
        epilog=(
            "示例: python -m companion_memory --mock  |  "
            "python -m companion_memory chat --mock  |  "
            "python -m companion_memory proactive --mock"
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "--home",
        default=None,
        help="bot_home 目录（默认 ./bot_home，或环境变量 COMPANION_HOME）",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="使用确定性 mock，不调用真实模型，不需要 API key",
    )
    parser.add_argument(
        "--date", default=None, help="覆盖今天日期 YYYY-MM-DD（演示/测试用）"
    )
    parser.add_argument("--host", default="127.0.0.1", help="网页服务监听地址")
    parser.add_argument("--port", type=int, default=8000, help="网页服务端口")
    parser.add_argument(
        "--consolidate-every",
        type=int,
        default=chat.DEFAULT_CONSOLIDATE_EVERY,
        help="每 N 轮自动整理记忆（0 关闭）",
    )

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add_shared(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--home", default=argparse.SUPPRESS, help="bot_home 目录"
        )
        subparser.add_argument(
            "--mock",
            action="store_true",
            default=argparse.SUPPRESS,
            help="使用确定性 mock",
        )
        subparser.add_argument(
            "--date", default=argparse.SUPPRESS, help="覆盖今天日期 YYYY-MM-DD"
        )

    serve_parser = sub.add_parser(
        "serve", aliases=["web"], help="启动本地网页聊天（默认命令）"
    )
    add_shared(serve_parser)
    serve_parser.add_argument(
        "--host", default=argparse.SUPPRESS, help="监听地址（默认 127.0.0.1）"
    )
    serve_parser.add_argument(
        "--port", type=int, default=argparse.SUPPRESS, help="端口（默认 8000）"
    )
    serve_parser.add_argument(
        "--consolidate-every",
        type=int,
        default=argparse.SUPPRESS,
        help="每 N 轮自动整理记忆（0 关闭）",
    )

    chat_parser = sub.add_parser(
        "chat", help="命令行对话（交互式，或用 --message 发一轮）"
    )
    add_shared(chat_parser)
    chat_parser.add_argument(
        "--message", "-m", default=None, help="发送一条消息后退出"
    )
    chat_parser.add_argument(
        "--consolidate-every",
        type=int,
        default=argparse.SUPPRESS,
        help="每 N 轮自动整理记忆（0 关闭）",
    )
    chat_parser.add_argument(
        "--recent-limit",
        type=int,
        default=chat.DEFAULT_RECENT_MESSAGES,
        help="带入上下文的历史消息条数（默认 20）",
    )
    chat_parser.add_argument(
        "--max-topics",
        type=int,
        default=chat.DEFAULT_MAX_TOPICS,
        help="每轮最多带入几个 memory 主题文件（默认 3）",
    )

    consolidate_parser = sub.add_parser("consolidate", help="手动运行一次记忆整理")
    add_shared(consolidate_parser)
    consolidate_parser.add_argument(
        "--recent-limit",
        type=int,
        default=chat.DEFAULT_RECENT_MESSAGES,
        help="交给整理器的最近消息条数（默认 20）",
    )

    proactive_parser = sub.add_parser(
        "proactive", help="生成一条主动问候（供外部 cron/计划任务调用）"
    )
    add_shared(proactive_parser)

    return parser


def _resolve_home(args: argparse.Namespace) -> memory.BotHome | None:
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
            f"找不到 bot_home 目录: {path}\n"
            "请在仓库根目录运行（默认 ./bot_home），或用 --home 指定目录。",
            file=sys.stderr,
        )
        return None
    return memory.BotHome(path)


def _parse_day(args: argparse.Namespace) -> date:
    raw = getattr(args, "date", None)
    if not raw:
        return date.today()
    try:
        return memory.coerce_day(raw)
    except ValueError as exc:
        raise ValueError(f"--date 格式必须是 YYYY-MM-DD: {raw!r}") from exc


def _print_applied(applied: memory.ApplyResult) -> None:
    if applied.index_lines_added:
        print("MEMORY.md 新增索引:")
        for line in applied.index_lines_added:
            print("  " + line)
    if applied.files_written:
        print("写入文件: " + ", ".join(applied.files_written))
    if applied.journal_file:
        print(f"追加日记: {applied.journal_file}")
        if applied.journal_line:
            print("  - " + applied.journal_line)


def _cmd_serve(args: argparse.Namespace) -> int:
    home = _resolve_home(args)
    if home is None:
        return 2
    state = ServerState(
        home=home,
        mock=bool(getattr(args, "mock", False)),
        consolidate_every=int(getattr(args, "consolidate_every", chat.DEFAULT_CONSOLIDATE_EVERY)),
    )
    host = getattr(args, "host", "127.0.0.1")
    port = int(getattr(args, "port", 8000))
    if not 0 <= port <= 65535:
        print(f"端口不合法: {port}", file=sys.stderr)
        return 2
    try:
        serve(state, host=host, port=port)
    except OSError as exc:
        print(f"无法启动服务器: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_chat(args: argparse.Namespace) -> int:
    home = _resolve_home(args)
    if home is None:
        return 2
    try:
        today = _parse_day(args)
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
            )
        except (LLMError, ValueError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        print(result.reply)
        if result.consolidated:
            print("（已自动整理记忆）")
        elif result.consolidation_error:
            print(f"（整理记忆失败：{result.consolidation_error}）", file=sys.stderr)
        return 0

    name = memory.character_name(home)
    print(
        f"与「{name}」对话（mock={mock}，每 {every} 轮自动整理；"
        "输入 exit 退出）"
    )
    while True:
        try:
            line = input("你> ")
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
            )
        except (LLMError, ValueError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            continue
        print(f"{name}> {result.reply}")
        if result.consolidated:
            print("（已自动整理记忆）")
        elif result.consolidation_error:
            print(f"（整理记忆失败：{result.consolidation_error}）", file=sys.stderr)
    return 0


def _cmd_consolidate(args: argparse.Namespace) -> int:
    home = _resolve_home(args)
    if home is None:
        return 2
    try:
        today = _parse_day(args)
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
        )
    except (memory.ConsolidationError, LLMError, ValueError) as exc:
        print(f"整理失败: {exc}", file=sys.stderr)
        return 1
    _print_applied(applied)
    return 0


def _cmd_proactive(args: argparse.Namespace) -> int:
    home = _resolve_home(args)
    if home is None:
        return 2
    try:
        today = _parse_day(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        greeting = proactive.generate_proactive(
            home, mock=bool(getattr(args, "mock", False)), today=today
        )
    except (LLMError, ValueError) as exc:
        print(f"生成失败: {exc}", file=sys.stderr)
        return 1
    print(greeting)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "serve"
    if command in ("serve", "web"):
        return _cmd_serve(args)
    if command == "chat":
        return _cmd_chat(args)
    if command == "consolidate":
        return _cmd_consolidate(args)
    if command == "proactive":
        return _cmd_proactive(args)
    parser.error(f"未知命令: {command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
