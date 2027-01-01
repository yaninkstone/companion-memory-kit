from __future__ import annotations

import os
import unittest
from datetime import date

from companion_memory import memory
from companion_memory.memory import (
    BotHome,
    ConsolidationError,
    PathNotAllowed,
    apply_consolidation,
    select_memory_topics,
    validate_consolidation,
    validate_write_path,
)

from tests.support import make_home, snapshot_files


class MemoryReadTests(unittest.TestCase):
    def test_reads_sample_home(self) -> None:
        home = make_home(self)
        self.assertIn("小满", home.read_soul())
        self.assertIn("团子", home.read_memory_index())
        self.assertEqual(home.list_topic_paths(), ["memory/notes.md"])
        self.assertIn("橘猫", home.read_topic("memory/notes.md"))
        self.assertIn("新年", home.read_journal("2026-01-01"))
        self.assertEqual(home.recent_journal(2)[0][0], "2026-01-01")
        self.assertIn("想要", home.read_wants())
        self.assertEqual(memory.character_name(home), "小满")

    def test_missing_files_return_empty_values(self) -> None:
        home = make_home(self, copy_sample=False)
        self.assertEqual(home.read_soul(), "")
        self.assertEqual(home.read_memory_index(), "")
        self.assertEqual(home.read_wants(), "")
        self.assertEqual(home.read_journal("2026-01-02"), "")
        self.assertEqual(home.recent_journal(), [])
        self.assertEqual(home.list_topic_paths(), [])
        self.assertEqual(home.read_recent_messages(), [])
        self.assertEqual(memory.character_name(home), "陪伴者")

    def test_recent_journal_sorted_desc_and_limited(self) -> None:
        home = make_home(self, copy_sample=False)
        for day in ("2026-01-01", "2026-01-03", "2026-01-02"):
            home.append_journal(day, [f"entry {day}"])
        (home.root / "journal" / "notes.md").write_text("ignored", encoding="utf-8")
        recent = home.recent_journal(2)
        self.assertEqual([item[0] for item in recent], ["2026-01-03", "2026-01-02"])
        self.assertEqual(home.recent_journal(0), [])

    def test_conversation_roundtrip_and_limit(self) -> None:
        home = make_home(self, copy_sample=False)
        for index in range(1, 26):
            role = "user" if index % 2 else "assistant"
            home.append_conversation(role, f"m{index}")
        recent = home.read_recent_messages(20)
        self.assertEqual(len(recent), 20)
        self.assertEqual(recent[0]["content"], "m6")
        self.assertEqual(recent[-1]["content"], "m25")
        self.assertNotIn("ts", recent[0])
        self.assertEqual(len(home.read_recent_messages(500)), 25)

        with home.conversation_path.open("a", encoding="utf-8") as handle:
            handle.write("not-json\n")
            handle.write('{"role": "system", "content": "skip me"}\n')
            handle.write('{"role": "user", "content": 123}\n')
        self.assertEqual(len(home.read_recent_messages(500)), 25)

    def test_state_loading_and_note_consolidated(self) -> None:
        home = make_home(self, copy_sample=False)
        self.assertEqual(home.turns_since_consolidate(), 0)
        home.save_state({"turns_since_consolidate": 4})
        self.assertEqual(home.turns_since_consolidate(), 4)
        home.set_turns_since_consolidate(3)
        self.assertEqual(home.turns_since_consolidate(), 3)
        home.set_turns_since_consolidate(-5)
        self.assertEqual(home.turns_since_consolidate(), 0)
        home.set_turns_since_consolidate(2)
        home.note_consolidated()
        state = home.load_state()
        self.assertEqual(state["turns_since_consolidate"], 0)
        self.assertIn("last_consolidated_at", state)
        home.state_path.write_text("{broken", encoding="utf-8")
        self.assertEqual(home.turns_since_consolidate(), 0)
        home.state_path.write_text('{"turns_since_consolidate": -3}', encoding="utf-8")
        self.assertEqual(home.turns_since_consolidate(), 0)

    def test_character_name_falls_back_without_heading(self) -> None:
        home = make_home(self, copy_sample=False)
        (home.root / "SOUL.md").write_text("没有标题\n", encoding="utf-8")
        self.assertEqual(memory.character_name(home), "陪伴者")
        (home.root / "SOUL.md").write_text("# 阿砚\n\n正文\n", encoding="utf-8")
        self.assertEqual(memory.character_name(home), "阿砚")

    def test_utf8_bom_files_are_read_without_bom(self) -> None:
        home = make_home(self, copy_sample=False)
        (home.root / "SOUL.md").write_text(
            "\ufeff# 阿砚\n\n正文\n", encoding="utf-8"
        )
        (home.root / "MEMORY.md").write_text(
            "\ufeff# 记忆索引\n\n- 事实\n", encoding="utf-8"
        )
        (home.root / "memory").mkdir(parents=True, exist_ok=True)
        (home.root / "memory" / "notes.md").write_text(
            "\ufeff# 主题\n\n- 细节\n", encoding="utf-8"
        )
        (home.root / "notes").mkdir(parents=True, exist_ok=True)
        (home.root / "notes" / "wants.md").write_text(
            "\ufeff# 想要\n\n- 看海\n", encoding="utf-8"
        )
        (home.root / "journal").mkdir(parents=True, exist_ok=True)
        (home.root / "journal" / "2026-01-02.md").write_text(
            "\ufeff# 2026-01-02\n\n- 日记\n", encoding="utf-8"
        )
        texts = [
            home.read_soul(),
            home.read_memory_index(),
            home.read_topic("memory/notes.md"),
            home.read_wants(),
            home.read_journal("2026-01-02"),
            home.recent_journal(2)[0][1],
        ]
        self.assertEqual(memory.character_name(home), "阿砚")
        self.assertTrue(home.read_soul().startswith("# 阿砚"))
        self.assertTrue(home.read_memory_index().startswith("# 记忆索引"))
        self.assertTrue(home.read_topic("memory/notes.md").startswith("# 主题"))
        self.assertTrue(home.read_wants().startswith("# 想要"))
        self.assertTrue(home.read_journal("2026-01-02").startswith("# 2026-01-02"))
        for text in texts:
            self.assertNotIn("\ufeff", text)

    def test_utf8_bom_state_and_conversation_are_parsed(self) -> None:
        home = make_home(self, copy_sample=False)
        home.state_path.write_text(
            '\ufeff{"turns_since_consolidate": 2}', encoding="utf-8"
        )
        self.assertEqual(home.turns_since_consolidate(), 2)
        home.conversation_path.write_text(
            '\ufeff{"role": "user", "content": "first"}\n'
            '\ufeff{"role": "assistant", "content": "second"}\n',
            encoding="utf-8",
        )
        self.assertEqual(
            home.read_recent_messages(),
            [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "second"},
            ],
        )

    def test_writes_after_reading_bom_file_have_no_bom(self) -> None:
        home = make_home(self, copy_sample=False)
        (home.root / "MEMORY.md").write_bytes(
            "\ufeff# 记忆索引\n\n- A\n".encode("utf-8")
        )
        self.assertEqual(home.append_memory_index(["A", "B"]), ["- B"])
        raw = (home.root / "MEMORY.md").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn("- B", home.read_memory_index())

    def test_append_writes_preserve_non_utf8_bytes(self) -> None:
        home = make_home(self, copy_sample=False)
        gbk = "旧记事\r\n第二行\r\n".encode("gbk")
        for rel, write, read in [
            (
                "memory/k.md",
                lambda: home.write_file("memory/k.md", "new line", mode="append"),
                lambda: (home.root / "memory" / "k.md").read_bytes(),
            ),
            (
                "MEMORY.md",
                lambda: home.append_memory_index(["- new fact"]),
                lambda: (home.root / "MEMORY.md").read_bytes(),
            ),
            (
                "journal/2026-01-02.md",
                lambda: home.append_journal("2026-01-02", ["new entry"]),
                lambda: (home.root / "journal" / "2026-01-02.md").read_bytes(),
            ),
        ]:
            with self.subTest(file=rel):
                path = home.root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(gbk)
                write()
                raw = read()
                self.assertIn("旧记事".encode("gbk"), raw)
                self.assertIn("第二行".encode("gbk"), raw)
                self.assertNotIn(b"\xef\xbf\xbd", raw)
                self.assertIn(b"new ", raw)


class WhitelistWriteTests(unittest.TestCase):
    def test_write_file_allows_whitelisted_paths(self) -> None:
        home = make_home(self, copy_sample=False)
        home.write_file("MEMORY.md", "# 记忆索引\n\n- 事实")
        home.write_file("memory/topic.md", "# 主题\n\n- 细节")
        home.write_file("notes/wants.md", "# 想要\n\n- 看海\n", mode="append")
        home.write_file("journal/2026-01-02.md", "# 2026-01-02\n\n- 日记")
        self.assertTrue((home.root / "MEMORY.md").is_file())
        self.assertIn("- 事实", home.read_memory_index())
        self.assertIn("- 细节", home.read_topic("memory/topic.md"))
        self.assertIn("- 看海", home.read_wants())
        self.assertIn("日记", home.read_journal("2026-01-02"))
        raw = (home.root / "memory" / "topic.md").read_bytes()
        self.assertNotIn(b"\r\n", raw)

    def test_write_file_append_separates_sections(self) -> None:
        home = make_home(self, copy_sample=False)
        home.write_file("memory/topic.md", "A")
        home.write_file("memory/topic.md", "B", mode="append")
        self.assertEqual(home.read_topic("memory/topic.md"), "A\n\nB\n")
        home.write_file("memory/topic.md", "C\n", mode="append")
        self.assertEqual(home.read_topic("memory/topic.md"), "A\n\nB\n\nC\n")
        home.write_file("memory/new.md", "fresh", mode="append")
        self.assertEqual(home.read_topic("memory/new.md"), "fresh\n")

    def test_write_file_rejects_paths_outside_whitelist(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        bad_paths = [
            "SOUL.md",
            "soul.md",
            "./SOUL.md",
            "../SOUL.md",
            "memory/../SOUL.md",
            "memory/../../evil.md",
            "/tmp/evil.md",
            "C:/evil.md",
            "memory\\evil.md",
            "other/notes.md",
            "memory/sub/notes.md",
            "memory/notes.txt",
            "memory/.hidden.md",
            "memory/.md",
            "memory/CON.md",
            "journal/2026-1-2.md",
            "journal/not-a-date.md",
            "journal/2026-02-30.md",
            "notes/",
            "",
            "   ",
            "memory//notes.md",
            "memory/./notes.md",
            "MEMORY.md/extra",
        ]
        for rel_path in bad_paths:
            with self.subTest(path=rel_path):
                with self.assertRaises(PathNotAllowed):
                    home.write_file(rel_path, "hacked")
        self.assertEqual(snapshot_files(home.root), before)

    def test_validate_write_path_allows_memory_index_but_consolidation_does_not(self) -> None:
        home = make_home(self, copy_sample=False)
        resolved = validate_write_path(home.root, "MEMORY.md")
        self.assertEqual(resolved, (home.root / "MEMORY.md").resolve())
        with self.assertRaises(PathNotAllowed):
            validate_write_path(home.root, "MEMORY.md", allow_memory_index=False)

    def test_write_file_rejects_bad_arguments(self) -> None:
        home = make_home(self, copy_sample=False)
        with self.assertRaises(TypeError):
            home.write_file("memory/topic.md", 123)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            home.write_file("memory/topic.md", "x", mode="delete")

    def test_symlink_targets_are_rejected(self) -> None:
        home = make_home(self)
        target = home.root / "SOUL.md"
        evil = home.root / "memory" / "evil.md"
        try:
            os.symlink(target, evil)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this system")
        soul_before = target.read_text(encoding="utf-8")
        with self.assertRaises(PathNotAllowed):
            home.write_file("memory/evil.md", "hacked")
        self.assertEqual(target.read_text(encoding="utf-8"), soul_before)

    def test_append_memory_index_dedupes(self) -> None:
        home = make_home(self, copy_sample=False)
        home.write_file("MEMORY.md", "# 记忆索引\n\n- A\n")
        added = home.append_memory_index(["- A", "B", "- B", "C"])
        self.assertEqual(added, ["- B", "- C"])
        text = home.read_memory_index()
        self.assertEqual(text.count("- A"), 1)
        self.assertEqual(text.count("- B"), 1)
        self.assertEqual(text.count("- C"), 1)
        self.assertEqual(home.append_memory_index(["A", "B", "C"]), [])

    def test_append_memory_index_creates_file_when_missing(self) -> None:
        home = make_home(self, copy_sample=False)
        added = home.append_memory_index(["第一条"])
        self.assertEqual(added, ["- 第一条"])
        self.assertEqual(home.read_memory_index(), "# 记忆索引\n\n- 第一条\n")

    def test_append_journal_creates_and_appends(self) -> None:
        home = make_home(self, copy_sample=False)
        rel = home.append_journal(date(2026, 1, 2), ["first", "- second"])
        self.assertEqual(rel, "journal/2026-01-02.md")
        self.assertEqual(
            home.read_journal("2026-01-02"),
            "# 2026-01-02\n\n- first\n- second\n",
        )
        home.append_journal("2026-01-02", ["third"])
        self.assertEqual(
            home.read_journal("2026-01-02"),
            "# 2026-01-02\n\n- first\n- second\n- third\n",
        )
        empty_rel = home.append_journal("2026-01-03", ["   "])
        self.assertEqual(empty_rel, "journal/2026-01-03.md")
        self.assertFalse((home.root / "journal" / "2026-01-03.md").exists())


class KeywordSelectionTests(unittest.TestCase):
    def _make_topics(self) -> BotHome:
        home = make_home(self, copy_sample=False)
        home.write_file("memory/cat.md", "# 团子\n\n橘猫团子喜欢趴在键盘上睡觉。")
        home.write_file("memory/game.md", "# 游戏\n\n阿澈在做像素风解谜游戏。")
        home.write_file("memory/jazz.md", "# Jazz\n\n阿澈喜欢听 jazz 和 blues。")
        home.write_file("memory/notes.md", "# 其他\n\n一些零散近况。")
        return home

    def test_keyword_selection_prefers_matching_topic(self) -> None:
        home = self._make_topics()
        selected = select_memory_topics(home, "今天团子又趴在键盘上了", limit=3)
        self.assertEqual(selected[0], "memory/cat.md")
        self.assertIn("memory/cat.md", selected)
        self.assertNotIn("memory/jazz.md", selected)

    def test_english_keywords_are_case_insensitive(self) -> None:
        home = self._make_topics()
        selected = select_memory_topics(home, "I really enjoy JAZZ music", limit=3)
        self.assertEqual(selected, ["memory/jazz.md"])

    def test_selection_returns_at_most_three(self) -> None:
        home = make_home(self, copy_sample=False)
        for index in range(4):
            home.write_file(
                f"memory/topic{index}.md", f"# 团子 {index}\n\n团子 团子 团子"
            )
        selected = select_memory_topics(home, "团子", limit=10)
        self.assertEqual(len(selected), 3)
        self.assertEqual(len(select_memory_topics(home, "团子", limit=2)), 2)

    def test_falls_back_to_notes_then_first_topic(self) -> None:
        home = self._make_topics()
        self.assertEqual(
            select_memory_topics(home, "完全无关的话题 xyz", limit=3),
            ["memory/notes.md"],
        )
        (home.root / "memory" / "notes.md").unlink()
        self.assertEqual(
            select_memory_topics(home, "完全无关的话题 xyz", limit=3),
            ["memory/cat.md"],
        )
        home2 = make_home(self, copy_sample=False)
        self.assertEqual(select_memory_topics(home2, "团子"), [])


class ConsolidationTests(unittest.TestCase):
    def test_apply_consolidation_writes_whitelisted_files_only(self) -> None:
        home = make_home(self)
        soul_before = home.read_soul()
        original_memory = home.read_memory_index()
        original_notes = home.read_topic("memory/notes.md")
        payload = {
            "memory_index_lines": [
                "- 阿澈最近在学做手冲咖啡（详见 memory/notes.md）",
                "阿澈周末想去看海",
            ],
            "files": [
                {
                    "path": "memory/notes.md",
                    "mode": "append",
                    "content": "## 最近提到\n\n- 在学做手冲咖啡",
                },
                {
                    "path": "notes/wants.md",
                    "mode": "replace",
                    "content": "# 小满的想要与近况\n\n- 想学会手冲咖啡",
                },
                {
                    "path": "journal/2026-01-02.md",
                    "mode": "append",
                    "content": "- 手工日记条目",
                },
            ],
            "journal": "阿澈说最近在学做手冲咖啡。",
        }
        result = apply_consolidation(home, payload, day=date(2026, 1, 2))
        self.assertEqual(
            result.index_lines_added,
            (
                "- 阿澈最近在学做手冲咖啡（详见 memory/notes.md）",
                "- 阿澈周末想去看海",
            ),
        )
        self.assertEqual(
            result.files_written,
            ("memory/notes.md", "notes/wants.md", "journal/2026-01-02.md"),
        )
        self.assertEqual(result.journal_file, "journal/2026-01-02.md")
        self.assertEqual(result.journal_line, "阿澈说最近在学做手冲咖啡。")

        self.assertEqual(home.read_soul(), soul_before)
        memory_text = home.read_memory_index()
        self.assertTrue(memory_text.startswith(original_memory.rstrip()))
        self.assertIn("- 阿澈最近在学做手冲咖啡（详见 memory/notes.md）", memory_text)
        self.assertIn("- 阿澈周末想去看海", memory_text)
        notes_text = home.read_topic("memory/notes.md")
        self.assertTrue(notes_text.startswith(original_notes.rstrip()))
        self.assertIn("## 最近提到", notes_text)
        self.assertIn("- 想学会手冲咖啡", home.read_wants())
        journal_text = home.read_journal("2026-01-02")
        self.assertTrue(journal_text.startswith("# 2026-01-02\n\n"))
        self.assertIn("- 手工日记条目", journal_text)
        self.assertIn("- 阿澈说最近在学做手冲咖啡。", journal_text)

    def test_index_lines_are_normalized_and_deduped_in_payload(self) -> None:
        home = make_home(self, copy_sample=False)
        payload = {
            "memory_index_lines": ["事实一", "* 事实二", "- 事实一", "  * 事实一  "],
            "files": [],
            "journal": "",
        }
        result = apply_consolidation(home, payload, day=date(2026, 1, 2))
        self.assertEqual(result.index_lines_added, ("- 事实一", "- 事实二"))
        self.assertEqual(home.read_memory_index().count("- 事实一"), 1)

    def test_existing_index_lines_are_not_duplicated(self) -> None:
        home = make_home(self)
        existing = home.read_memory_index().splitlines()[-1]
        payload = {
            "memory_index_lines": [existing, "全新的索引事实"],
            "files": [],
            "journal": "",
        }
        result = apply_consolidation(home, payload, day=date(2026, 1, 2))
        self.assertEqual(result.index_lines_added, ("- 全新的索引事实",))
        self.assertEqual(home.read_memory_index().count(existing), 1)

    def test_invalid_payloads_raise_and_write_nothing(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        bad_payloads = [
            None,
            [],
            "text",
            {"unknown_key": 1},
            {"memory_index_lines": "not a list"},
            {"memory_index_lines": [123]},
            {"memory_index_lines": ["line1\nline2"]},
            {"memory_index_lines": ["   "]},
            {"memory_index_lines": ["x" * 501]},
            {"memory_index_lines": ["-"]},
            {"files": "not a list"},
            {"files": ["memory/notes.md"]},
            {"files": [{"path": "memory/notes.md"}]},
            {"files": [{"content": "x"}]},
            {"files": [{"path": 123, "content": "x"}]},
            {"files": [{"path": "memory/notes.md", "content": 123}]},
            {"files": [{"path": "memory/notes.md", "content": "   "}]},
            {"files": [{"path": "memory/notes.md", "content": "x", "mode": "delete"}]},
            {"files": [{"path": "memory/notes.md", "content": "x", "extra": 1}]},
            {"files": [{"path": "memory/notes.md", "content": "x" * 20001}]},
            {"files": [{"path": "SOUL.md", "content": "hacked"}]},
            {"files": [{"path": "soul.md", "content": "hacked"}]},
            {"files": [{"path": "MEMORY.md", "content": "hacked"}]},
            {"files": [{"path": "memory/../SOUL.md", "content": "hacked"}]},
            {"files": [{"path": "../evil.md", "content": "hacked"}]},
            {"files": [{"path": "/tmp/evil.md", "content": "hacked"}]},
            {"files": [{"path": "other/evil.md", "content": "hacked"}]},
            {"files": [{"path": "journal/bad.md", "content": "hacked"}]},
            {"files": [{"path": "memory/evil.txt", "content": "hacked"}]},
            {"journal": ["not", "a", "string"]},
            {"journal": "line1\nline2"},
            {"journal": "x" * 501},
            {"memory_index_lines": [], "files": [], "journal": ""},
            {"memory_index_lines": [], "files": [], "journal": "   "},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=repr(payload)[:80]):
                with self.assertRaises(ConsolidationError):
                    validate_consolidation(home, payload)
                with self.assertRaises(ConsolidationError):
                    apply_consolidation(home, payload, day=date(2026, 1, 2))
        self.assertEqual(snapshot_files(home.root), before)

    def test_valid_first_file_plus_invalid_second_writes_nothing(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        payload = {
            "memory_index_lines": ["- should not be written"],
            "files": [
                {"path": "memory/notes.md", "mode": "append", "content": "new"},
                {"path": "SOUL.md", "mode": "replace", "content": "hacked"},
            ],
            "journal": "should not be written",
        }
        with self.assertRaises(ConsolidationError):
            apply_consolidation(home, payload, day=date(2026, 1, 2))
        self.assertEqual(snapshot_files(home.root), before)
        self.assertIn("小满", home.read_soul())


if __name__ == "__main__":
    unittest.main()
