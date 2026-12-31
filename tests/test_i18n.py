from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from unittest import mock

from companion_memory import chat, i18n, llm, memory, proactive
from companion_memory.llm import MissingAPIKeyError, ResponseParseError
from companion_memory.server import CompanionHandler, ServerState, make_server

from tests.support import REPO_ROOT, make_home

FIXED_DAY = date(2026, 1, 2)


def _run_cli(
    args: list[str],
    *,
    input_text: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("COMPANION_LANG", None)
    env["PYTHONIOENCODING"] = "utf-8"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "companion_memory", *args],
        cwd=REPO_ROOT,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


class LanguageResolutionTests(unittest.TestCase):
    def test_precedence_and_validation(self) -> None:
        self.assertEqual(i18n.resolve_lang(None, env={}), "zh")
        self.assertEqual(i18n.resolve_lang(None, env={"COMPANION_LANG": "en"}), "en")
        self.assertEqual(i18n.resolve_lang("zh", env={"COMPANION_LANG": "en"}), "zh")
        self.assertEqual(i18n.resolve_lang(" EN "), "en")
        with self.assertRaises(i18n.InvalidLanguageError):
            i18n.resolve_lang("fr")
        with self.assertRaises(i18n.InvalidLanguageError):
            i18n.resolve_lang(None, env={"COMPANION_LANG": "fr"})


class CliLanguageTests(unittest.TestCase):
    def test_en_help_global_subcommand_and_env(self) -> None:
        root_help = _run_cli(["--lang", "en", "--help"])
        self.assertEqual(root_help.returncode, 0, root_help.stderr)
        self.assertIn("A minimal reference implementation", root_help.stdout)
        self.assertIn("Command-line chat", root_help.stdout)
        self.assertIn("--lang", root_help.stdout)
        self.assertIn("COMPANION_LANG", root_help.stdout)
        self.assertNotIn("长记忆 AI 陪伴 bot", root_help.stdout)

        chat_help = _run_cli(["chat", "--lang", "en", "--help"])
        self.assertEqual(chat_help.returncode, 0, chat_help.stderr)
        self.assertIn("--message", chat_help.stdout)
        self.assertIn("Send one message and exit", chat_help.stdout)
        self.assertNotIn("发送一条消息后退出", chat_help.stdout)

        env_help = _run_cli(["--help"], extra_env={"COMPANION_LANG": "en"})
        self.assertEqual(env_help.returncode, 0, env_help.stderr)
        self.assertIn("A minimal reference implementation", env_help.stdout)

        # Explicit --lang beats COMPANION_LANG.
        override = _run_cli(
            ["--lang", "zh", "--help"], extra_env={"COMPANION_LANG": "en"}
        )
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertIn("长记忆 AI 陪伴 bot", override.stdout)
        self.assertNotIn("A minimal reference implementation", override.stdout)

    def test_invalid_lang_exits_2_with_clear_error(self) -> None:
        cases = [
            _run_cli(["--lang", "fr", "--help"]),
            _run_cli(["chat", "--lang", "fr"]),
            _run_cli(["--help"], extra_env={"COMPANION_LANG": "fr"}),
        ]
        for completed in cases:
            with self.subTest(stderr=completed.stderr):
                self.assertEqual(completed.returncode, 2)
                self.assertIn("--lang", completed.stderr)
                self.assertIn("zh", completed.stderr)
                self.assertIn("en", completed.stderr)
                self.assertIn("fr", completed.stderr)

    def test_en_cli_error_messages(self) -> None:
        home = make_home(self)
        missing = str(home.root.parent / "no-such-home")
        missing_result = _run_cli(
            ["chat", "--mock", "--lang", "en", "--home", missing]
        )
        self.assertEqual(missing_result.returncode, 2)
        self.assertIn("bot_home directory not found", missing_result.stderr)
        self.assertNotIn("找不到", missing_result.stderr)

        bad_date = _run_cli(
            [
                "proactive",
                "--mock",
                "--lang",
                "en",
                "--date",
                "2026/01/02",
                "--home",
                str(home.root),
            ]
        )
        self.assertEqual(bad_date.returncode, 2)
        self.assertIn("--date must use YYYY-MM-DD", bad_date.stderr)
        self.assertNotIn("格式必须是", bad_date.stderr)

    def test_en_chat_mock_reply_and_consolidation(self) -> None:
        home = make_home(self)
        completed = _run_cli(
            [
                "--lang",
                "en",
                "chat",
                "--mock",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
                "--message",
                "I started learning pour-over coffee today",
                "--consolidate-every",
                "1",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("(mock reply)", completed.stdout)
        self.assertIn(
            "I started learning pour-over coffee today", completed.stdout
        )
        self.assertIn(
            "(memory consolidated automatically)", completed.stdout
        )
        self.assertNotIn("（mock 回复）", completed.stdout)
        self.assertNotIn("（已自动整理记忆）", completed.stdout)
        self.assertIn(
            "- 2026-01-02 The user recently mentioned:",
            home.read_memory_index(),
        )
        self.assertNotIn("主人最近提到：", home.read_memory_index())
        notes = home.read_topic("memory/notes.md")
        self.assertIn("## Recently mentioned", notes)
        self.assertIn("The user recently mentioned:", home.read_journal("2026-01-02"))

        # COMPANION_LANG=en alone also switches the chat reply language.
        home_env = make_home(self)
        env_chat = _run_cli(
            [
                "chat",
                "--mock",
                "--home",
                str(home_env.root),
                "--date",
                "2026-01-02",
                "--consolidate-every",
                "0",
                "--message",
                "hello",
            ],
            extra_env={"COMPANION_LANG": "en"},
        )
        self.assertEqual(env_chat.returncode, 0, env_chat.stderr)
        self.assertIn("(mock reply)", env_chat.stdout)
        self.assertNotIn("（mock 回复）", env_chat.stdout)

    def test_en_proactive_cli_and_zh_default_unchanged(self) -> None:
        home = make_home(self)
        en_proactive = _run_cli(
            [
                "proactive",
                "--mock",
                "--lang",
                "en",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
            ]
        )
        self.assertEqual(en_proactive.returncode, 0, en_proactive.stderr)
        self.assertIn("Today is 2026-01-02.", en_proactive.stdout)
        self.assertNotIn("今天是", en_proactive.stdout)

        zh_help = _run_cli(["--help"])
        self.assertEqual(zh_help.returncode, 0, zh_help.stderr)
        self.assertIn("长记忆 AI 陪伴 bot", zh_help.stdout)
        self.assertNotIn("--lang en", zh_help.stdout)

        home_zh = make_home(self)
        zh_chat = _run_cli(
            [
                "chat",
                "--mock",
                "--home",
                str(home_zh.root),
                "--date",
                "2026-01-02",
                "--message",
                "今天和团子一起写代码",
                "--consolidate-every",
                "1",
            ]
        )
        self.assertEqual(zh_chat.returncode, 0, zh_chat.stderr)
        self.assertIn("（mock 回复）", zh_chat.stdout)
        self.assertIn("（已自动整理记忆）", zh_chat.stdout)
        self.assertIn("主人最近提到：", home_zh.read_memory_index())


class PromptAndMessageLanguageTests(unittest.TestCase):
    def test_en_system_prompt_responds_in_user_language(self) -> None:
        home = make_home(self)
        prompt, selected = chat.build_system_prompt(
            home, "hello there", lang="en"
        )
        self.assertEqual(selected, ["memory/notes.md"])
        self.assertIn("in the user's language", prompt)
        self.assertIn("[Persona SOUL.md]", prompt)
        self.assertIn("[Memory index MEMORY.md]", prompt)
        self.assertIn("[Relevant memory files]", prompt)
        self.assertIn("[Response guidelines]", prompt)
        self.assertNotIn("用自然、真诚的中文回应", prompt)
        self.assertNotIn("【回答要求】", prompt)
        self.assertIn("# 小满", prompt)

        with self.assertRaises(ValueError) as empty_ctx:
            chat.build_turn_context(home, "  ", lang="en")
        self.assertIn("Message must not be empty", str(empty_ctx.exception))
        with self.assertRaises(ValueError) as long_ctx:
            chat.build_turn_context(
                home, "x" * (chat.MAX_USER_MESSAGE_CHARS + 1), lang="en"
            )
        self.assertIn("maximum 4000 characters", str(long_ctx.exception))

    def test_en_consolidation_prompt_and_mock_output(self) -> None:
        home = make_home(self)
        home.append_conversation("user", "I like jazz")
        home.append_conversation("assistant", "Nice")
        messages = chat.build_consolidation_messages(
            home, recent_limit=20, day=FIXED_DAY, lang="en"
        )
        system = messages[0]["content"]
        user = messages[1]["content"]
        self.assertIn("Output only one JSON object", system)
        self.assertIn("never modify SOUL.md", system)
        self.assertIn("memory_index_lines", system)
        self.assertIn('"files"', system)
        self.assertIn('"journal"', system)
        self.assertIn("[SOUL.md]", system)
        self.assertNotIn("绝对不能修改 SOUL.md", system)
        self.assertIn("Today's date: 2026-01-02", user)
        self.assertIn("Recent conversation:", user)
        self.assertIn("User: I like jazz", user)
        self.assertIn("You: Nice", user)
        self.assertNotIn("对方：", user)

        home2 = make_home(self)
        chat.run_turn(
            home2,
            "I like jazz",
            mock=True,
            consolidate_every=0,
            today=FIXED_DAY,
            lang="en",
        )
        applied = chat.consolidate_and_reset(
            home2, mock=True, today=FIXED_DAY, lang="en"
        )
        self.assertEqual(applied.files_written, ("memory/notes.md",))
        self.assertIn(
            "The user recently mentioned:", home2.read_memory_index()
        )
        self.assertIn("## Recently mentioned", home2.read_topic("memory/notes.md"))

    def test_en_proactive_prompt_and_mock_greeting(self) -> None:
        home = make_home(self)
        day = date(2026, 3, 14)
        messages = proactive.build_proactive_messages(home, day=day, lang="en")
        system = messages[0]["content"]
        user = messages[1]["content"]
        self.assertIn("send the user a short proactive greeting", system)
        self.assertIn("[Persona SOUL.md]", system)
        self.assertIn("[Memory index MEMORY.md]", system)
        self.assertIn("[notes/wants.md (your wants and recent life)]", system)
        self.assertIn("[Recent journal]", system)
        self.assertNotIn("主动给对方发一条简短问候", system)
        self.assertIn("Today is 2026-03-14 (Saturday).", user)
        self.assertNotIn("主动问候", user)

        greeting = proactive.generate_proactive(
            home, mock=True, today=FIXED_DAY, lang="en"
        )
        self.assertIn("Today is 2026-01-02.", greeting)
        self.assertIn("How have you been?", greeting)
        self.assertNotIn("今天是", greeting)
        self.assertNotIn("\n", greeting)

    def test_en_llm_errors_and_mock_replies(self) -> None:
        with self.assertRaises(MissingAPIKeyError) as missing:
            llm.complete(
                [{"role": "user", "content": "hi"}], env={}, lang="en"
            )
        self.assertIn("OPENAI_API_KEY is not set", str(missing.exception))
        self.assertNotIn("未设置", str(missing.exception))

        with self.assertRaises(ResponseParseError) as empty:
            llm.parse_json_object("", lang="en")
        self.assertIn("Model output is empty", str(empty.exception))
        with self.assertRaises(ResponseParseError) as bad:
            llm.parse_json_object("not json", lang="en")
        self.assertIn("Could not parse a JSON object", str(bad.exception))

        chat_reply = llm.mock_response("chat", {"message": "hello"}, lang="en")
        self.assertIn("(mock reply)", chat_reply)
        self.assertIn("hello", chat_reply)
        self.assertNotIn("（mock 回复）", chat_reply)

        raw = llm.complete(
            [{"role": "user", "content": "placeholder"}],
            mock=True,
            mock_kind="consolidate",
            mock_context={"last_user_message": "pour-over coffee"},
            lang="en",
        )
        data = json.loads(raw)
        self.assertEqual(set(data), {"memory_index_lines", "files", "journal"})
        self.assertIn("The user recently mentioned:", data["journal"])
        self.assertIn("## Recently mentioned", data["files"][0]["content"])
        self.assertEqual(data["files"][0]["path"], "memory/notes.md")
        self.assertNotIn(
            "主人最近提到", data["memory_index_lines"][0] + data["journal"]
        )

    def test_en_memory_errors_and_fallback_name(self) -> None:
        home = make_home(self)
        with self.assertRaises(memory.PathNotAllowed) as path_error:
            memory.validate_write_path(home.root, "SOUL.md", lang="en")
        self.assertIn("not in the writable whitelist", str(path_error.exception))

        with self.assertRaises(memory.ConsolidationError) as cons_error:
            memory.validate_consolidation(
                home,
                {"files": [{"path": "SOUL.md", "content": "hacked"}]},
                lang="en",
            )
        message = str(cons_error.exception)
        self.assertIn("files[0].path is invalid", message)
        self.assertIn("not in the writable whitelist", message)
        self.assertNotIn("不合法", message)

        empty_home = make_home(self, copy_sample=False)
        self.assertEqual(
            memory.character_name(empty_home, lang="en"), "Companion"
        )
        self.assertEqual(memory.character_name(empty_home), "陪伴者")


class ServerLanguageTests(unittest.TestCase):
    def _start_server(self, lang: str | None) -> None:
        self.home = make_home(self)
        self.state = ServerState(
            home=self.home, mock=True, consolidate_every=2, lang=lang
        )
        self._log_patch = mock.patch.object(
            CompanionHandler, "log_message", lambda *args, **kwargs: None
        )
        self._log_patch.start()
        self.addCleanup(self._log_patch.stop)
        self.httpd = make_server(self.state, host="127.0.0.1", port=0)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True
        )
        self.thread.start()

        def shutdown() -> None:
            self.httpd.shutdown()
            self.thread.join(timeout=5)
            self.httpd.server_close()

        self.addCleanup(shutdown)
        host, port = self.httpd.server_address[:2]
        self.base = f"http://127.0.0.1:{port}"

    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: object | None = None,
    ) -> tuple[int, str]:
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")

    def test_en_page_api_and_errors(self) -> None:
        self._start_server("en")
        status, body = self._request("/")
        self.assertEqual(status, 200)
        self.assertIn('<html lang="en">', body)
        for text in ("Consolidate now", "Send", "Memory", "mock mode"):
            self.assertIn(text, body)
        for text in ("立即整理", "发送", "记忆", "说点什么"):
            self.assertNotIn(text, body)
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", body))

        status, body = self._request("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(state["lang"], "en")

        status, body = self._request(
            "/chat", method="POST", payload={"message": "   "}
        )
        self.assertEqual(status, 400)
        self.assertIn("message must be a non-empty string", json.loads(body)["error"])
        self.assertNotIn("必须", json.loads(body)["error"])

        status, body = self._request(
            "/consolidate", method="POST", payload={}
        )
        self.assertEqual(status, 400)
        self.assertIn(
            "There is no recent conversation to consolidate",
            json.loads(body)["error"],
        )

        status, body = self._request(
            "/chat", method="POST", payload={"message": "hello"}
        )
        self.assertEqual(status, 200)
        reply = json.loads(body)["reply"]
        self.assertIn("(mock reply)", reply)
        self.assertNotIn("（mock 回复）", reply)

    def test_zh_page_default_unchanged(self) -> None:
        self._start_server(None)
        status, body = self._request("/")
        self.assertEqual(status, 200)
        self.assertIn('<html lang="zh-CN">', body)
        for text in ("立即整理", "发送", "记忆"):
            self.assertIn(text, body)
        self.assertNotIn('<html lang="en">', body)

        status, body = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["lang"], "zh")


if __name__ == "__main__":
    unittest.main()
