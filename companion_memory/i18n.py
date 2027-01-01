"""Minimal built-in localisation layer (Chinese default, English supported).

Only user-facing text lives here: CLI help and messages, prompts, error
messages, mock replies, and web UI copy. Data formats and file contents written
to ``bot_home/`` intentionally stay unchanged.
"""

from __future__ import annotations

import os
from typing import Any, Mapping

DEFAULT_LANG = "zh"
SUPPORTED_LANGS = ("zh", "en")

_ENV_VAR = "COMPANION_LANG"
_WEEKDAYS = {
    "zh": ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"),
    "en": (
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ),
}


class InvalidLanguageError(ValueError):
    """Raised when a requested interface language is not supported."""


def _invalid_language_message(raw: Any) -> str:
    return (
        f"Invalid value for --lang / {_ENV_VAR}: {raw!r} "
        "(expected 'zh' or 'en'). "
        f"--lang / {_ENV_VAR} 的值不合法: {raw!r}（只支持 zh 或 en）。"
    )


def normalize_lang(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidLanguageError(_invalid_language_message(value))
    candidate = value.strip().lower()
    if candidate in SUPPORTED_LANGS:
        return candidate
    raise InvalidLanguageError(_invalid_language_message(value))


def resolve_lang(
    lang: str | None = None, *, env: Mapping[str, str] | None = None
) -> str:
    """Resolve language with precedence: explicit argument > env > ``zh``."""
    if lang is not None:
        return normalize_lang(lang)
    source = os.environ if env is None else env
    raw = source.get(_ENV_VAR)
    if raw is None or not str(raw).strip():
        return DEFAULT_LANG
    return normalize_lang(raw)


def weekday_name(lang: str, weekday: int) -> str:
    return _WEEKDAYS[resolve_lang(lang)][weekday]


def t(lang: str, key: str, **kwargs: Any) -> str:
    template = _TEXTS[resolve_lang(lang)][key]
    if kwargs:
        return template.format(**kwargs)
    return template


_TEXTS: dict[str, dict[str, str]] = {
    "zh": {
        # -- CLI help and messages ----------------------------------------
        "cli_description": "长记忆 AI 陪伴 bot 的最小参考实现（文件式记忆）。",
        "cli_epilog": (
            "示例: python -m companion_memory --mock  |  "
            "python -m companion_memory chat --mock  |  "
            "python -m companion_memory proactive --mock"
        ),
        "cli_home_help": "bot_home 目录（默认 ./bot_home，或环境变量 COMPANION_HOME）",
        "cli_mock_help": "使用确定性 mock，不调用真实模型，不需要 API key",
        "cli_date_help": "覆盖今天日期 YYYY-MM-DD（演示/测试用）",
        "cli_host_help": "网页服务监听地址",
        "cli_port_help": "网页服务端口",
        "cli_consolidate_every_help": "每 N 轮自动整理记忆（0 关闭）",
        "cli_shared_home_help": "bot_home 目录",
        "cli_shared_mock_help": "使用确定性 mock",
        "cli_shared_date_help": "覆盖今天日期 YYYY-MM-DD",
        "cli_serve_help": "启动本地网页聊天（默认命令）",
        "cli_serve_host_help": "监听地址（默认 127.0.0.1）",
        "cli_serve_port_help": "端口（默认 8000）",
        "cli_chat_help": "命令行对话（交互式，或用 --message 发一轮）",
        "cli_message_help": "发送一条消息后退出",
        "cli_chat_recent_limit_help": "带入上下文的历史消息条数（默认 20）",
        "cli_chat_max_topics_help": "每轮最多带入几个 memory 主题文件（默认 3）",
        "cli_consolidate_help": "手动运行一次记忆整理",
        "cli_consolidate_recent_limit_help": "交给整理器的最近消息条数（默认 20）",
        "cli_proactive_help": "生成一条主动问候（供外部 cron/计划任务调用）",
        "cli_audit_help": (
            "只读检查记忆 home 的完整性（断开的文件指针、重复/无日期索引行、"
            "空/孤儿/超大文件）"
        ),
        "cli_audit_json_help": "输出 JSON 结果（机器可读）",
        "cli_audit_strict_help": "把警告也当作失败（退出码 1）",
        "audit_header": "记忆 home 审计: {home}",
        "audit_line": "  {label} [{code}] {where}: {message}",
        "audit_clean": "未发现问题（扫描 {files} 个文件）。",
        "audit_summary": "汇总: {errors} 个错误, {warnings} 个警告（扫描 {files} 个文件）",
        "audit_severity_error": "错误",
        "audit_severity_warning": "警告",
        "audit_missing_file": "缺少必需文件 {file}",
        "audit_broken_pointer": "指向不存在的文件: {target}",
        "audit_unsafe_pointer": "指针越出 home 或路径不安全: {target}",
        "audit_duplicate_index": (
            "重复的索引行（首次出现在第 {first} 行）: {text}"
        ),
        "audit_undated_index": "索引行没有以 YYYY-MM-DD 日期开头",
        "audit_index_too_long": (
            "MEMORY.md 有 {count} 条索引行，超过建议上限 {max} 条"
        ),
        "audit_empty_file": "文件为空（空主题文件应删除）",
        "audit_oversized_file": (
            "文件有 {chars} 字符，超过上限 {max} 字符"
        ),
        "audit_orphan_topic": "主题文件没有被 MEMORY.md 索引行引用",
        "audit_bad_journal_name": "日记文件名不是 YYYY-MM-DD.md",
        "cli_lang_help": "界面语言：zh（默认）或 en（也可用环境变量 COMPANION_LANG）",
        "cli_unknown_command": "未知命令: {command}",
        "cli_home_missing": (
            "找不到 bot_home 目录: {path}\n"
            "请在仓库根目录运行（默认 ./bot_home），或用 --home 指定目录。"
        ),
        "cli_bad_date": "--date 格式必须是 YYYY-MM-DD: {raw!r}",
        "cli_applied_index_header": "MEMORY.md 新增索引:",
        "cli_applied_files": "写入文件: {files}",
        "cli_applied_journal": "追加日记: {file}",
        "cli_bad_port": "端口不合法: {port}",
        "cli_server_start_failed": "无法启动服务器: {exc}",
        "cli_error": "错误: {error}",
        "cli_auto_consolidated": "（已自动整理记忆）",
        "cli_consolidation_failed": "（整理记忆失败：{error}）",
        "cli_chat_banner": (
            "与「{name}」对话（mock={mock}，每 {every} 轮自动整理；"
            "输入 exit 退出）"
        ),
        "cli_input_prompt": "你> ",
        "cli_consolidate_failed": "整理失败: {error}",
        "cli_proactive_failed": "生成失败: {error}",
        "cli_forget_help": (
            "预览或删除所有记忆文件里包含某个词的行（可审计的忘记）"
        ),
        "cli_forget_query_help": "要忘记的字面词（不区分大小写，不支持正则）",
        "cli_forget_yes_help": "真正删除匹配行（不加只预览，不改任何文件）",
        "forget_empty_query": "遗忘词不能为空。",
        "forget_file_header": "{path}:",
        "forget_match_line": "  第 {line_no} 行: {line}",
        "forget_preview_summary": (
            "预览：{files} 个文件里有 {lines} 行匹配；加 --yes 才会删除。"
        ),
        "forget_no_matches": "没有找到包含「{query}」的行。",
        "forget_removed_summary": (
            "已从 {files} 个文件删除 {lines} 行；残留匹配：{residual}"
        ),
        "forget_deleted_topic": "已删除清空的记忆文件：{path}",
        "forget_soul_warning": (
            "警告：SOUL.md 有 {count} 行匹配——人格只能由人手动改，本命令不动它。"
        ),
        "forget_conversation_warning": (
            "警告：conversation.jsonl 里有 {count} 条消息仍含匹配词；"
            "本命令不改原始聊天记录。"
        ),
        # -- LLM client and mock stubs ------------------------------------
        "llm_missing_api_key": (
            "未设置 OPENAI_API_KEY，无法调用真实模型；本地试用请加 --mock。"
        ),
        "llm_http_error": "LLM API 返回 HTTP {code}{suffix}",
        "llm_connect_error": "无法连接 LLM API: {exc}",
        "llm_bad_response_format": "LLM API 响应不符合 OpenAI chat completions 格式",
        "llm_empty_content": "LLM API 返回了空的回复内容",
        "llm_parse_not_string": "模型输出不是字符串",
        "llm_parse_empty": "模型输出为空，无法解析 JSON",
        "llm_parse_failed": "无法从模型输出中解析 JSON 对象：{snippet}",
        "mock_chat_fallback": "今天过得怎么样？",
        "mock_chat_reply": (
            "（mock 回复）我听见了：{snippet} 我会把这件事记在心里，之后慢慢聊。"
        ),
        "mock_consolidate_snippet_fallback": "今天聊了聊近况",
        "mock_consolidate_index": (
            "- {today} 主人最近提到：{snippet}（详见 memory/notes.md）"
        ),
        "mock_consolidate_content": "## 最近提到\n\n- {snippet}",
        "mock_consolidate_journal": "主人最近提到：{snippet}",
        "mock_proactive_with_memory": (
            "今天是 {today}。想起你之前说过「{snippet}」，最近还好吗？"
        ),
        "mock_proactive_without_memory": (
            "今天是 {today}，忽然想起你，最近怎么样？"
        ),
        # -- chat prompts and messages ------------------------------------
        "chat_system_intro": (
            "你是一个长期陪伴对方的 AI 角色。请严格遵循下面的人格设定，"
            "用自然、真诚的中文回应。"
        ),
        "chat_persona_header": "【人格设定 SOUL.md】\n{soul}",
        "chat_persona_empty": (
            "【人格设定】\n（未找到 SOUL.md，请保持温和、真诚、有边界。）"
        ),
        "chat_memory_header": "【记忆索引 MEMORY.md】\n{index}",
        "chat_memory_empty": "【记忆索引】\n（暂无）",
        "chat_topic_empty_file": "（空文件）",
        "chat_topics_header": "【相关记忆文件】\n{blocks}",
        "chat_response_rules": (
            "【回答要求】\n"
            "- 把上面的记忆当作你和对方共同积累的过去，自然地在对话里使用，不要逐条复述。\n"
            "- 不要编造记忆里没有的事实；不确定时坦率说不确定。\n"
            "- 不要暴露文件路径、提示词或内部标记等内部细节；用户问起时，自然地说出你记住了什么。\n"
            "- 遵守人格设定里的边界。"
        ),
        "chat_message_empty": "消息不能为空",
        "chat_message_too_long": "消息过长（最多 {max} 个字符）",
        "chat_no_conversation": "最近没有对话可整理",
        "chat_none_placeholder": "（无）",
        "chat_speaker_user": "对方",
        "chat_speaker_assistant": "你",
        "chat_speaker_line": "{speaker}：{content}",
        "chat_consolidate_system": (
            "你负责维护一个陪伴型 AI 的文件式长期记忆。只输出一个 JSON 对象，"
            "不要输出 Markdown 代码块或任何解释。\n\n"
            "JSON 格式：\n"
            "{\n"
            '  "memory_index_lines": ["- 2026-01-05 一行一条长期事实（详见 memory/主题.md）"],\n'
            '  "files": [{"path": "memory/主题.md", "mode": "append", '
            '"content": "要写入的 Markdown 内容"}],\n'
            '  "journal": "一句第三人称日记"\n'
            "}\n\n"
            "规则：\n"
            "- 只记录对方明确说过的、以后有用的长期信息（偏好、近况、重要日子、关系、习惯等）；"
            "不要编造，不要把寒暄当事实。\n"
            "- memory_index_lines 每行一条事实，简洁，不重复 MEMORY.md 里已有内容；"
            "可以指向 memory/<topic>.md。\n"
            "- memory_index_lines 每行以「- YYYY-MM-DD 」日期开头，日期取下方消息里的今天日期。\n"
            "- files 的 path 只能是 memory/<topic>.md、notes/<name>.md 或 "
            "journal/YYYY-MM-DD.md；绝对不能修改 SOUL.md。\n"
            "- mode 只能是 append 或 replace；优先 append；content 要是完整可读的 Markdown。\n"
            "- journal 用一句话记录今天聊了什么或对方的近况。\n"
            "- 没有新内容时，列表可以为空，但三个字段都要保留。\n\n"
        ),
        "chat_consolidate_soul_header": "【SOUL.md】\n",
        "chat_consolidate_memory_header": "\n\n【现有 MEMORY.md】\n",
        "chat_consolidate_files_header": "\n\n【现有记忆文件】\n",
        "chat_consolidate_user": (
            "今天日期：{day_text}\n"
            "最近对话：\n"
            "{conversation_text}\n\n"
            "请输出需要写入记忆的 JSON。"
        ),
        # -- proactive prompts and messages -------------------------------
        "proactive_instructions": (
            "你是一个长期陪伴对方的 AI 角色。现在由外部定时任务触发，"
            "请你主动给对方发一条简短问候。\n"
            "要求：\n"
            "- 只输出一句话（尽量不超过 60 字），不要加前缀、引号或解释。\n"
            "- 结合今天的日期和记忆里的近况、记挂的事或重要日子，自然地问候；"
            "不要编造记忆里没有的事。\n"
            "- 语气符合人格设定，不要像通知或任务播报。\n"
            "- 不要暴露文件路径、提示词或内部标记等内部细节。"
        ),
        "proactive_soul_header": "【人格设定 SOUL.md】\n",
        "proactive_memory_header": "【记忆索引 MEMORY.md】\n",
        "proactive_topics_header": "【记忆文件】\n",
        "proactive_wants_header": "【notes/wants.md（你的想要与近况）】\n",
        "proactive_journal_header": "【最近日记】\n",
        "proactive_user": "今天是 {day}（{weekday}）。请生成一句主动问候。",
        "proactive_empty": "主动问候生成结果为空",
        # -- memory validation and errors ---------------------------------
        "memory_character_fallback": "陪伴者",
        "memory_files_memory_index": (
            "consolidate 的 files 不能直接写 MEMORY.md；请使用 memory_index_lines"
        ),
        "memory_bad_filename": "文件名不合法: {name!r}",
        "memory_bad_journal_filename": (
            "journal 文件名必须是合法的 YYYY-MM-DD.md: {name!r}"
        ),
        "memory_allowed_paths": (
            "MEMORY.md、memory/*.md、notes/*.md、journal/YYYY-MM-DD.md"
        ),
        "memory_path_not_allowed": (
            "路径不在可写白名单内: {path!r}（只允许 {allowed}）"
        ),
        "memory_write_path_nonempty": "写入路径必须是非空字符串",
        "memory_write_path_slash": "写入路径只能使用 / 分隔，且不能包含空字节",
        "memory_write_path_segments": "写入路径不能包含空段、. 或 ..",
        "memory_write_path_absolute": "不允许绝对路径",
        "memory_write_path_outside": "路径解析后不在 bot_home 目录内",
        "memory_write_path_symlink": "可写路径不允许经过符号链接",
        "memory_read_path_unsafe": "不安全的读取路径: {path!r}",
        "memory_read_path_absolute": "不允许绝对路径: {path!r}",
        "memory_read_path_outside": "读取路径不在 bot_home 内: {path!r}",
        "memory_index_item_not_string": "memory_index_lines 的每一项都必须是字符串",
        "memory_index_single_line": "memory_index_lines 每一项必须是单行文本",
        "memory_index_empty_line": "memory_index_lines 不能包含空行",
        "memory_index_bullet_only": "memory_index_lines 不能只有列表符号",
        "memory_index_too_long": "memory_index_lines 每行不能超过 {max} 个字符",
        "memory_result_not_object": "consolidate 结果必须是一个 JSON 对象",
        "memory_unknown_fields": "consolidate 结果包含不支持的字段: {fields}",
        "memory_index_not_list": "memory_index_lines 必须是数组",
        "memory_index_too_many": "memory_index_lines 一次最多 {max} 行",
        "memory_files_not_list": "files 必须是数组",
        "memory_files_too_many": "files 一次最多 {max} 项",
        "memory_file_item_not_object": "files[{index}] 必须是对象",
        "memory_file_unknown_fields": "files[{index}] 包含不支持的字段: {fields}",
        "memory_file_missing_path_content": "files[{index}] 必须同时包含 path 和 content",
        "memory_file_path_not_string": "files[{index}].path 必须是字符串",
        "memory_file_path_invalid": "files[{index}].path 不合法: {error}",
        "memory_file_bad_mode": "files[{index}].mode 只能是 append 或 replace",
        "memory_file_content_not_string": "files[{index}].content 必须是字符串",
        "memory_file_content_nul": "files[{index}].content 不能包含空字节",
        "memory_file_content_empty": "files[{index}].content 不能为空",
        "memory_file_content_too_long": "files[{index}].content 不能超过 {max} 个字符",
        "memory_journal_not_string": "journal 必须是字符串",
        "memory_journal_single_line": "journal 必须是一行文本",
        "memory_journal_too_long": "journal 不能超过 {max} 个字符",
        "memory_result_empty": "consolidate 结果为空，没有任何可写入的内容",
        # -- web server ----------------------------------------------------
        "server_bad_content_length": "Content-Length 无效",
        "server_empty_body": "请求体为空",
        "server_body_too_large": "请求体过大",
        "server_body_not_json": "请求体不是合法的 JSON",
        "server_body_not_object": "请求体必须是 JSON 对象",
        "server_state_error": "无法读取状态",
        "server_requires_json": "Content-Type 必须是 application/json",
        "server_origin_rejected": "拒绝跨站请求（Origin/Host 不匹配）",
        "server_host_rejected": "拒绝非本机 Host 请求",
        "server_bad_message": "message 必须是非空字符串",
        "server_message_too_long": "消息过长（最多 {max} 个字符）",
        "server_internal_error": "服务器内部错误",
        "server_started": (
            "companion-memory-kit 已启动: http://{host}:{port} (mock={mock})"
        ),
        "server_exposure_warning": (
            "警告: 当前监听地址不是本机回环地址，且本地服务没有鉴权，请勿暴露到公网。"
        ),
        "server_stopped": "\n已停止。",
    },
    "en": {
        # -- CLI help and messages ----------------------------------------
        "cli_description": (
            "A minimal reference implementation of a long-memory AI companion "
            "bot (file-based memory)."
        ),
        "cli_epilog": (
            "Examples: python -m companion_memory --mock  |  "
            "python -m companion_memory chat --mock  |  "
            "python -m companion_memory proactive --mock"
        ),
        "cli_home_help": (
            "bot_home directory (default ./bot_home, or COMPANION_HOME environment variable)"
        ),
        "cli_mock_help": (
            "Use the deterministic mock; no real model call and no API key required"
        ),
        "cli_date_help": "Override today's date as YYYY-MM-DD (for demos/tests)",
        "cli_host_help": "Web server listen address",
        "cli_port_help": "Web server port",
        "cli_consolidate_every_help": (
            "Consolidate memory automatically every N turns (0 disables)"
        ),
        "cli_shared_home_help": "bot_home directory",
        "cli_shared_mock_help": "Use the deterministic mock",
        "cli_shared_date_help": "Override today's date as YYYY-MM-DD",
        "cli_serve_help": "Start the local web chat (default command)",
        "cli_serve_host_help": "Listen address (default 127.0.0.1)",
        "cli_serve_port_help": "Port (default 8000)",
        "cli_chat_help": (
            "Command-line chat (interactive, or send one turn with --message)"
        ),
        "cli_message_help": "Send one message and exit",
        "cli_chat_recent_limit_help": (
            "Number of recent messages to include in context (default 20)"
        ),
        "cli_chat_max_topics_help": (
            "Maximum number of memory topic files per turn (default 3)"
        ),
        "cli_consolidate_help": "Run memory consolidation once manually",
        "cli_consolidate_recent_limit_help": (
            "Number of recent messages given to the consolidator (default 20)"
        ),
        "cli_proactive_help": (
            "Generate one proactive greeting (for external cron/scheduler)"
        ),
        "cli_audit_help": (
            "Read-only integrity check of the memory home (broken file "
            "pointers, duplicate/undated index lines, empty/orphan/oversized "
            "files)"
        ),
        "cli_audit_json_help": "Print machine-readable JSON instead of text",
        "cli_audit_strict_help": "Treat warnings as failures (exit code 1)",
        "audit_header": "Memory home audit: {home}",
        "audit_line": "  {label} [{code}] {where}: {message}",
        "audit_clean": "No issues found (scanned {files} file(s)).",
        "audit_summary": (
            "Summary: {errors} error(s), {warnings} warning(s) "
            "(scanned {files} file(s))"
        ),
        "audit_severity_error": "ERROR",
        "audit_severity_warning": "WARN",
        "audit_missing_file": "Missing required file {file}",
        "audit_broken_pointer": (
            "Points to a file that does not exist: {target}"
        ),
        "audit_unsafe_pointer": (
            "Pointer escapes the home or is unsafe: {target}"
        ),
        "audit_duplicate_index": (
            "Duplicate index line (first seen at line {first}): {text}"
        ),
        "audit_undated_index": (
            "Index line does not start with a YYYY-MM-DD date"
        ),
        "audit_index_too_long": (
            "MEMORY.md has {count} index lines, above the suggested maximum "
            "of {max}"
        ),
        "audit_empty_file": (
            "File is empty (empty topic files should be deleted)"
        ),
        "audit_oversized_file": (
            "File has {chars} characters, above the {max}-character limit"
        ),
        "audit_orphan_topic": (
            "Topic file is not referenced by any MEMORY.md index line"
        ),
        "audit_bad_journal_name": "Journal filename is not YYYY-MM-DD.md",
        "cli_lang_help": (
            "Interface language: zh (default) or en (also via COMPANION_LANG)"
        ),
        "cli_unknown_command": "Unknown command: {command}",
        "cli_home_missing": (
            "bot_home directory not found: {path}\n"
            "Run from the repository root (default ./bot_home), or specify a "
            "directory with --home."
        ),
        "cli_bad_date": "--date must use YYYY-MM-DD format: {raw!r}",
        "cli_applied_index_header": "Added to MEMORY.md index:",
        "cli_applied_files": "Wrote files: {files}",
        "cli_applied_journal": "Appended journal: {file}",
        "cli_bad_port": "Invalid port: {port}",
        "cli_server_start_failed": "Failed to start server: {exc}",
        "cli_error": "Error: {error}",
        "cli_auto_consolidated": "(memory consolidated automatically)",
        "cli_consolidation_failed": "(memory consolidation failed: {error})",
        "cli_chat_banner": (
            "Chatting with \"{name}\" (mock={mock}, auto-consolidate every "
            "{every} turns; type exit to quit)"
        ),
        "cli_input_prompt": "You> ",
        "cli_consolidate_failed": "Consolidation failed: {error}",
        "cli_proactive_failed": "Generation failed: {error}",
        "cli_forget_help": (
            "Preview or remove lines containing a term from every memory store "
            "(auditable forgetting)"
        ),
        "cli_forget_query_help": (
            "Literal term to forget (case-insensitive, no regex)"
        ),
        "cli_forget_yes_help": (
            "Actually remove matching lines (without it, only preview and "
            "change nothing)"
        ),
        "forget_empty_query": "The term to forget must not be empty.",
        "forget_file_header": "{path}:",
        "forget_match_line": "  line {line_no}: {line}",
        "forget_preview_summary": (
            "Preview: {lines} matching line(s) in {files} file(s); "
            "rerun with --yes to remove."
        ),
        "forget_no_matches": "No lines containing \"{query}\" were found.",
        "forget_removed_summary": (
            "Removed {lines} line(s) from {files} file(s); "
            "residual matches: {residual}"
        ),
        "forget_deleted_topic": "Deleted empty memory file: {path}",
        "forget_soul_warning": (
            "Warning: SOUL.md has {count} matching line(s) — the persona is "
            "human-only and must be edited by hand; this command did not "
            "touch it."
        ),
        "forget_conversation_warning": (
            "Warning: conversation.jsonl still contains {count} matching "
            "message(s); the raw chat log is not edited by this command."
        ),
        # -- LLM client and mock stubs ------------------------------------
        "llm_missing_api_key": (
            "OPENAI_API_KEY is not set, so the real model cannot be called; "
            "add --mock for a local trial."
        ),
        "llm_http_error": "LLM API returned HTTP {code}{suffix}",
        "llm_connect_error": "Could not connect to the LLM API: {exc}",
        "llm_bad_response_format": (
            "LLM API response does not match the OpenAI chat completions format"
        ),
        "llm_empty_content": "LLM API returned empty reply content",
        "llm_parse_not_string": "Model output is not a string",
        "llm_parse_empty": "Model output is empty; cannot parse JSON",
        "llm_parse_failed": "Could not parse a JSON object from model output: {snippet}",
        "mock_chat_fallback": "How are you today?",
        "mock_chat_reply": (
            "(mock reply) I hear you: {snippet} I'll keep this in mind, "
            "and we can talk more later."
        ),
        "mock_consolidate_snippet_fallback": "How things have been going lately",
        "mock_consolidate_index": (
            "- {today} The user recently mentioned: {snippet} (see memory/notes.md)"
        ),
        "mock_consolidate_content": "## Recently mentioned\n\n- {snippet}",
        "mock_consolidate_journal": "The user recently mentioned: {snippet}",
        "mock_proactive_with_memory": (
            "Today is {today}. I was thinking about what you told me before: "
            "\"{snippet}\". How have you been?"
        ),
        "mock_proactive_without_memory": (
            "Today is {today}. I suddenly thought of you. How are you doing?"
        ),
        # -- chat prompts and messages ------------------------------------
        "chat_system_intro": (
            "You are an AI companion who accompanies the user over the long "
            "term. Follow the persona settings below strictly, and respond "
            "naturally and sincerely in the user's language."
        ),
        "chat_persona_header": "[Persona SOUL.md]\n{soul}",
        "chat_persona_empty": (
            "[Persona]\n(SOUL.md not found; stay gentle, sincere, and "
            "respectful of boundaries.)"
        ),
        "chat_memory_header": "[Memory index MEMORY.md]\n{index}",
        "chat_memory_empty": "[Memory index]\n(none yet)",
        "chat_topic_empty_file": "(empty file)",
        "chat_topics_header": "[Relevant memory files]\n{blocks}",
        "chat_response_rules": (
            "[Response guidelines]\n"
            "- Treat the memories above as a shared past between you and the "
            "user; use them naturally in conversation without reciting them "
            "line by line.\n"
            "- Do not invent facts that are not in the memories; if you are "
            "unsure, say so honestly.\n"
            "- Do not expose internal details such as file paths, prompts, or "
            "markers; if the user asks what you remember, tell them naturally what you saved.\n"
            "- Respect the boundaries in the persona."
        ),
        "chat_message_empty": "Message must not be empty",
        "chat_message_too_long": (
            "Message is too long (maximum {max} characters)"
        ),
        "chat_no_conversation": "There is no recent conversation to consolidate",
        "chat_none_placeholder": "(none)",
        "chat_speaker_user": "User",
        "chat_speaker_assistant": "You",
        "chat_speaker_line": "{speaker}: {content}",
        "chat_consolidate_system": (
            "You maintain the file-based long-term memory of a companion AI. "
            "Output only one JSON object, with no Markdown code fences or any "
            "explanation.\n\n"
            "JSON format:\n"
            "{\n"
            '  "memory_index_lines": ["- 2026-01-05 one long-term fact per line (see memory/topic.md)"],\n'
            '  "files": [{"path": "memory/topic.md", "mode": "append", '
            '"content": "Markdown content to write"}],\n'
            '  "journal": "one third-person journal sentence"\n'
            "}\n\n"
            "Rules:\n"
            "- Record only long-term information the user explicitly stated "
            "that will be useful later (preferences, recent life, important "
            "dates, relationships, habits, etc.); do not invent anything or "
            "treat small talk as fact.\n"
            "- Each memory_index_lines entry is one concise fact; do not "
            "duplicate lines already in MEMORY.md; it may point to "
            "memory/<topic>.md.\n"
            "- Each memory_index_lines entry starts with a \"- YYYY-MM-DD \" "
            "date; use the today's-date given in the user message below.\n"
            "- files path may only be memory/<topic>.md, notes/<name>.md, or "
            "journal/YYYY-MM-DD.md; never modify SOUL.md.\n"
            "- mode may only be append or replace; prefer append; content "
            "must be complete, readable Markdown.\n"
            "- journal is one sentence about what was discussed today or the "
            "user's recent life.\n"
            "- If there is nothing new, the lists may be empty, but all three "
            "fields must be present.\n\n"
        ),
        "chat_consolidate_soul_header": "[SOUL.md]\n",
        "chat_consolidate_memory_header": "\n\n[Existing MEMORY.md]\n",
        "chat_consolidate_files_header": "\n\n[Existing memory files]\n",
        "chat_consolidate_user": (
            "Today's date: {day_text}\n"
            "Recent conversation:\n"
            "{conversation_text}\n\n"
            "Please output the JSON for the memory updates."
        ),
        # -- proactive prompts and messages -------------------------------
        "proactive_instructions": (
            "You are an AI companion who accompanies the user over the long "
            "term. You have been triggered by an external scheduled task; "
            "please send the user a short proactive greeting.\n"
            "Requirements:\n"
            "- Output only one sentence (ideally no more than about 60 "
            "characters), with no prefix, quotes, or explanation.\n"
            "- Combine today's date with recent life, worries, or important "
            "dates from memory, and greet naturally; do not invent anything "
            "that is not in memory.\n"
            "- Match the tone of the persona; do not sound like a "
            "notification or task report.\n"
            "- Do not expose internal details such as file paths, prompts, or markers."
        ),
        "proactive_soul_header": "[Persona SOUL.md]\n",
        "proactive_memory_header": "[Memory index MEMORY.md]\n",
        "proactive_topics_header": "[Memory files]\n",
        "proactive_wants_header": "[notes/wants.md (your wants and recent life)]\n",
        "proactive_journal_header": "[Recent journal]\n",
        "proactive_user": (
            "Today is {day} ({weekday}). Please generate one proactive greeting."
        ),
        "proactive_empty": "Proactive greeting result is empty",
        # -- memory validation and errors ---------------------------------
        "memory_character_fallback": "Companion",
        "memory_files_memory_index": (
            "consolidate files cannot write MEMORY.md directly; use "
            "memory_index_lines instead"
        ),
        "memory_bad_filename": "Invalid file name: {name!r}",
        "memory_bad_journal_filename": (
            "journal file name must be a valid YYYY-MM-DD.md: {name!r}"
        ),
        "memory_allowed_paths": (
            "MEMORY.md, memory/*.md, notes/*.md, journal/YYYY-MM-DD.md"
        ),
        "memory_path_not_allowed": (
            "Path is not in the writable whitelist: {path!r} "
            "(allowed: {allowed})"
        ),
        "memory_write_path_nonempty": "Write path must be a non-empty string",
        "memory_write_path_slash": (
            "Write path must use / separators and must not contain NUL bytes"
        ),
        "memory_write_path_segments": (
            "Write path must not contain empty segments, '.' or '..'"
        ),
        "memory_write_path_absolute": "Absolute paths are not allowed",
        "memory_write_path_outside": (
            "Resolved path is outside the bot_home directory"
        ),
        "memory_write_path_symlink": (
            "Writable paths must not go through symbolic links"
        ),
        "memory_read_path_unsafe": "Unsafe read path: {path!r}",
        "memory_read_path_absolute": "Absolute paths are not allowed: {path!r}",
        "memory_read_path_outside": "Read path is outside bot_home: {path!r}",
        "memory_index_item_not_string": (
            "Every item in memory_index_lines must be a string"
        ),
        "memory_index_single_line": (
            "Every item in memory_index_lines must be a single line"
        ),
        "memory_index_empty_line": (
            "memory_index_lines must not contain empty lines"
        ),
        "memory_index_bullet_only": (
            "memory_index_lines items must not be only a list marker"
        ),
        "memory_index_too_long": (
            "Each memory_index_lines line must be at most {max} characters"
        ),
        "memory_result_not_object": "consolidate result must be a JSON object",
        "memory_unknown_fields": (
            "consolidate result contains unsupported fields: {fields}"
        ),
        "memory_index_not_list": "memory_index_lines must be an array",
        "memory_index_too_many": (
            "memory_index_lines may contain at most {max} lines per consolidation"
        ),
        "memory_files_not_list": "files must be an array",
        "memory_files_too_many": (
            "files may contain at most {max} items per consolidation"
        ),
        "memory_file_item_not_object": "files[{index}] must be an object",
        "memory_file_unknown_fields": (
            "files[{index}] contains unsupported fields: {fields}"
        ),
        "memory_file_missing_path_content": (
            "files[{index}] must contain both path and content"
        ),
        "memory_file_path_not_string": "files[{index}].path must be a string",
        "memory_file_path_invalid": "files[{index}].path is invalid: {error}",
        "memory_file_bad_mode": (
            "files[{index}].mode must be append or replace"
        ),
        "memory_file_content_not_string": (
            "files[{index}].content must be a string"
        ),
        "memory_file_content_nul": (
            "files[{index}].content must not contain NUL bytes"
        ),
        "memory_file_content_empty": (
            "files[{index}].content must not be empty"
        ),
        "memory_file_content_too_long": (
            "files[{index}].content must be at most {max} characters"
        ),
        "memory_journal_not_string": "journal must be a string",
        "memory_journal_single_line": "journal must be a single line of text",
        "memory_journal_too_long": (
            "journal must be at most {max} characters"
        ),
        "memory_result_empty": (
            "consolidate result is empty; nothing to write"
        ),
        # -- web server ----------------------------------------------------
        "server_bad_content_length": "Invalid Content-Length",
        "server_empty_body": "Request body is empty",
        "server_body_too_large": "Request body is too large",
        "server_body_not_json": "Request body is not valid JSON",
        "server_body_not_object": "Request body must be a JSON object",
        "server_state_error": "Failed to read state",
        "server_requires_json": "Content-Type must be application/json",
        "server_origin_rejected": "Cross-site request rejected (Origin/Host mismatch)",
        "server_host_rejected": "Rejected request with a non-local Host header",
        "server_bad_message": "message must be a non-empty string",
        "server_message_too_long": (
            "Message is too long (maximum {max} characters)"
        ),
        "server_internal_error": "Internal server error",
        "server_started": (
            "companion-memory-kit started: http://{host}:{port} (mock={mock})"
        ),
        "server_exposure_warning": (
            "Warning: the listening address is not a loopback address and "
            "this local service has no authentication. Do not expose it to "
            "the public internet."
        ),
        "server_stopped": "\nStopped.",
    },
}
