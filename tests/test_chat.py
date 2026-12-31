from __future__ import annotations

import json
import unittest
from datetime import date
from unittest import mock

from companion_memory import chat, memory
from companion_memory.llm import LLMError, ResponseParseError

from tests.support import make_home, snapshot_files

FIXED_DAY = date(2026, 1, 2)


def _append_history(home: memory.BotHome, count: int) -> None:
    for index in range(1, count + 1):
        role = "user" if index % 2 else "assistant"
        home.append_conversation(role, f"历史消息-{index:02d}")


class TurnContextTests(unittest.TestCase):
    def test_system_prompt_uses_keyword_selected_topic(self) -> None:
        home = make_home(self, copy_sample=False)
        (home.root / "SOUL.md").write_text("# 测试角色\n\n温和友好。", encoding="utf-8")
        home.write_file("MEMORY.md", "# 记忆索引\n\n- 索引事实")
        home.write_file("memory/cat.md", "# 猫\n\n专属标记-团子-橘猫")
        home.write_file("memory/game.md", "# 游戏\n\n专属标记-像素游戏")
        system_prompt, selected = chat.build_system_prompt(
            home, "今天团子又趴在键盘上了"
        )
        self.assertEqual(selected, ["memory/cat.md"])
        self.assertIn("专属标记-团子-橘猫", system_prompt)
        self.assertNotIn("专属标记-像素游戏", system_prompt)
        self.assertIn("# 测试角色", system_prompt)
        self.assertIn("- 索引事实", system_prompt)
        self.assertIn("### memory/cat.md", system_prompt)

    def test_turn_context_includes_limited_recent_history(self) -> None:
        home = make_home(self)
        _append_history(home, 25)
        context = chat.build_turn_context(
            home, "团子今天又趴在键盘上", recent_limit=20
        )
        self.assertEqual(len(context.messages), 21)
        self.assertEqual(context.messages[0]["role"], "system")
        self.assertIn("# 小满", context.messages[0]["content"])
        self.assertIn("记忆索引", context.messages[0]["content"])
        self.assertIn("橘猫", context.messages[0]["content"])
        self.assertIn("memory/notes.md", context.selected_memory)
        self.assertEqual(context.messages[1]["content"], "历史消息-07")
        self.assertEqual(context.messages[-2]["content"], "历史消息-25")
        self.assertEqual(context.messages[-1], {"role": "user", "content": "团子今天又趴在键盘上"})

        short = chat.build_turn_context(home, "你好", recent_limit=4)
        self.assertEqual(len(short.messages), 5)
        self.assertEqual(short.messages[1]["content"], "历史消息-23")
        self.assertEqual(short.messages[-1]["content"], "你好")

    def test_turn_context_rejects_bad_messages(self) -> None:
        home = make_home(self)
        for message in ["", "   ", "x" * (chat.MAX_USER_MESSAGE_CHARS + 1)]:
            with self.subTest(length=len(message)):
                with self.assertRaises(ValueError):
                    chat.build_turn_context(home, message)

    def test_consolidation_prompt_sections_and_recent_limit(self) -> None:
        home = make_home(self)
        _append_history(home, 25)
        messages = chat.build_consolidation_messages(
            home, recent_limit=20, day=FIXED_DAY
        )
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        system = messages[0]["content"]
        user = messages[1]["content"]
        self.assertIn("小满", system)
        self.assertIn("团子", system)
        self.assertIn("memory_index_lines", system)
        self.assertIn('"files"', system)
        self.assertIn('"journal"', system)
        self.assertIn("绝对不能修改 SOUL.md", system)
        self.assertIn("memory/notes.md", system)
        self.assertIn("2026-01-02", user)
        self.assertIn("历史消息-06", user)
        self.assertIn("历史消息-25", user)
        self.assertNotIn("历史消息-05", user)
        self.assertIn("对方：", user)
        self.assertIn("你：", user)


class MockChatTests(unittest.TestCase):
    def test_run_turn_logs_messages_and_turn_state(self) -> None:
        home = make_home(self)
        message = "今天团子又趴在键盘上了"
        result = chat.run_turn(
            home, message, mock=True, today=FIXED_DAY
        )
        self.assertFalse(result.consolidated)
        self.assertIsNone(result.consolidation_error)
        self.assertEqual(result.turns_since_consolidate, 1)
        self.assertEqual(result.selected_memory, ("memory/notes.md",))
        self.assertIn(message, result.reply)
        self.assertNotIn("\n", result.reply)
        self.assertEqual(home.turns_since_consolidate(), 1)
        conversation = home.read_recent_messages(10)
        self.assertEqual(len(conversation), 2)
        self.assertEqual(conversation[0], {"role": "user", "content": message})
        self.assertEqual(conversation[1], {"role": "assistant", "content": result.reply})
        self.assertFalse((home.root / "journal" / "2026-01-02.md").exists())

    def test_sixth_turn_triggers_consolidation_and_writes_memory(self) -> None:
        home = make_home(self)
        soul_before = (home.root / "SOUL.md").read_text(encoding="utf-8")
        last_result = None
        for number in range(1, 7):
            result = chat.run_turn(
                home,
                f"第{number}轮：今天和团子一起写代码",
                mock=True,
                today=FIXED_DAY,
            )
            if number < 6:
                self.assertFalse(result.consolidated)
                self.assertEqual(result.turns_since_consolidate, number)
            else:
                last_result = result
        assert last_result is not None
        self.assertTrue(last_result.consolidated)
        self.assertIsNone(last_result.consolidation_error)
        self.assertEqual(last_result.turns_since_consolidate, 0)
        self.assertIsNotNone(last_result.applied)
        assert last_result.applied is not None
        self.assertEqual(last_result.applied.files_written, ("memory/notes.md",))
        self.assertEqual(len(last_result.applied.index_lines_added), 1)
        self.assertEqual(last_result.applied.journal_file, "journal/2026-01-02.md")

        self.assertEqual(home.turns_since_consolidate(), 0)
        memory_text = home.read_memory_index()
        self.assertIn("团子", memory_text)
        self.assertIn("- 2026-01-02 主人最近提到：", memory_text)
        notes = home.read_topic("memory/notes.md")
        self.assertIn("橘猫", notes)
        self.assertIn("## 最近提到", notes)
        self.assertIn("- 团子", notes)
        journal = home.read_journal("2026-01-02")
        self.assertTrue(journal.startswith("# 2026-01-02\n\n"))
        self.assertIn("主人最近提到：", journal)
        self.assertEqual(
            (home.root / "SOUL.md").read_text(encoding="utf-8"), soul_before
        )
        self.assertEqual(len(home.read_recent_messages(100)), 12)

    def test_mock_chat_is_deterministic(self) -> None:
        home_a = make_home(self)
        home_b = make_home(self)
        for number in range(1, 7):
            message = f"第{number}轮：团子今天很乖"
            result_a = chat.run_turn(
                home_a, message, mock=True, today=FIXED_DAY
            )
            result_b = chat.run_turn(
                home_b, message, mock=True, today=FIXED_DAY
            )
            self.assertEqual(result_a.reply, result_b.reply)
            self.assertEqual(result_a.consolidated, result_b.consolidated)
        tracked = [
            "SOUL.md",
            "MEMORY.md",
            "memory/notes.md",
            "notes/wants.md",
            "journal/2026-01-02.md",
        ]
        for rel in tracked:
            self.assertEqual(
                (home_a.root / rel).read_bytes(), (home_b.root / rel).read_bytes(), rel
            )


class ConsolidationTests(unittest.TestCase):
    def test_manual_consolidate_resets_turns_and_dedupes_index(self) -> None:
        home = make_home(self)
        for number in range(1, 3):
            chat.run_turn(
                home,
                f"第{number}轮：最近在学手冲咖啡",
                mock=True,
                consolidate_every=0,
                today=FIXED_DAY,
            )
        self.assertEqual(home.turns_since_consolidate(), 2)
        applied = chat.consolidate_and_reset(
            home, mock=True, today=FIXED_DAY
        )
        self.assertEqual(home.turns_since_consolidate(), 0)
        self.assertIn("last_consolidated_at", home.load_state())
        self.assertEqual(applied.files_written, ("memory/notes.md",))
        self.assertEqual(len(applied.index_lines_added), 1)
        self.assertIn("手冲咖啡", home.read_memory_index())
        self.assertIn("手冲咖啡", home.read_topic("memory/notes.md"))
        self.assertIn("手冲咖啡", home.read_journal("2026-01-02"))

        second = chat.consolidate_and_reset(
            home, mock=True, today=FIXED_DAY
        )
        self.assertEqual(second.index_lines_added, ())
        self.assertEqual(second.files_written, ("memory/notes.md",))
        self.assertEqual(home.read_memory_index().count("手冲咖啡"), 1)

    def test_consolidate_without_conversation_raises_and_writes_nothing(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        with self.assertRaises(memory.ConsolidationError):
            chat.consolidate(home, mock=True, today=FIXED_DAY)
        self.assertEqual(snapshot_files(home.root), before)

    def test_consolidate_via_patched_llm_parses_fenced_json(self) -> None:
        home = make_home(self)
        home.append_conversation("user", "我最近开始学手冲咖啡了")
        home.append_conversation("assistant", "听起来不错呀")
        payload = {
            "memory_index_lines": ["- 阿澈最近在学手冲咖啡（详见 memory/notes.md）"],
            "files": [
                {
                    "path": "memory/notes.md",
                    "mode": "append",
                    "content": "## 咖啡\n\n- 最近在学手冲咖啡",
                }
            ],
            "journal": "阿澈说最近开始学手冲咖啡。",
        }
        raw = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
        with mock.patch(
            "companion_memory.chat.complete", return_value=raw
        ) as mocked:
            applied = chat.consolidate(home, mock=False, today=FIXED_DAY)
        mocked.assert_called_once()
        sent_messages = mocked.call_args.args[0]
        self.assertEqual(sent_messages[0]["role"], "system")
        self.assertEqual(mocked.call_args.kwargs["mock_kind"], "consolidate")
        self.assertEqual(applied.files_written, ("memory/notes.md",))
        self.assertIn("手冲咖啡", home.read_memory_index())
        self.assertIn("## 咖啡", home.read_topic("memory/notes.md"))
        self.assertIn("阿澈说最近开始学手冲咖啡。", home.read_journal("2026-01-02"))
        self.assertIn("小满", home.read_soul())

    def test_consolidate_rejects_bad_model_outputs_without_writing(self) -> None:
        home = make_home(self)
        home.append_conversation("user", "随便聊聊")
        home.append_conversation("assistant", "好呀")
        before = snapshot_files(home.root)
        bad_outputs = [
            ("not json at all", ResponseParseError),
            ('{"memory_index_lines": [], "files": [], "journal": ""}', memory.ConsolidationError),
            (
                json.dumps(
                    {
                        "memory_index_lines": ["- hacked"],
                        "files": [{"path": "SOUL.md", "content": "hacked"}],
                        "journal": "x",
                    }
                ),
                memory.ConsolidationError,
            ),
        ]
        for output, error_type in bad_outputs:
            with self.subTest(output=output[:40]):
                with mock.patch(
                    "companion_memory.chat.complete", return_value=output
                ):
                    with self.assertRaises(error_type):
                        chat.consolidate(home, mock=False, today=FIXED_DAY)
                self.assertEqual(snapshot_files(home.root), before)

    def test_consolidation_failure_reports_error_and_retries_next_turn(self) -> None:
        home = make_home(self)
        with mock.patch(
            "companion_memory.chat.complete",
            side_effect=["好的，我记住了。", "not json"],
        ):
            first = chat.run_turn(
                home,
                "今天开始学手冲咖啡",
                mock=False,
                consolidate_every=1,
                today=FIXED_DAY,
            )
        self.assertEqual(first.reply, "好的，我记住了。")
        self.assertFalse(first.consolidated)
        self.assertIsNotNone(first.consolidation_error)
        self.assertEqual(first.turns_since_consolidate, 1)
        self.assertEqual(home.turns_since_consolidate(), 1)
        self.assertEqual(len(home.read_recent_messages(10)), 2)

        good_payload = {
            "memory_index_lines": ["- 阿澈在学手冲咖啡（详见 memory/notes.md）"],
            "files": [],
            "journal": "阿澈提到在学手冲咖啡。",
        }
        with mock.patch(
            "companion_memory.chat.complete",
            side_effect=["真不错。", json.dumps(good_payload, ensure_ascii=False)],
        ) as mocked:
            second = chat.run_turn(
                home,
                "今天又练了一次",
                mock=False,
                consolidate_every=1,
                today=FIXED_DAY,
            )
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(second.consolidated)
        self.assertIsNone(second.consolidation_error)
        self.assertEqual(second.turns_since_consolidate, 0)
        self.assertIn("手冲咖啡", home.read_memory_index())
        self.assertIn("阿澈提到在学手冲咖啡。", home.read_journal("2026-01-02"))

    def test_model_llm_error_keeps_turn_for_retry(self) -> None:
        home = make_home(self)
        with mock.patch(
            "companion_memory.chat.complete",
            side_effect=["回复", LLMError("临时故障")],
        ):
            result = chat.run_turn(
                home,
                "你好",
                mock=False,
                consolidate_every=1,
                today=FIXED_DAY,
            )
        self.assertEqual(result.reply, "回复")
        self.assertFalse(result.consolidated)
        self.assertIn("临时故障", result.consolidation_error or "")
        self.assertEqual(home.turns_since_consolidate(), 1)


if __name__ == "__main__":
    unittest.main()
