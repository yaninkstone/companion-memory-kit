from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests.support import REPO_ROOT, make_home, snapshot_files


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("COMPANION_LANG", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "companion_memory", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _write_exact(path: Path, text: str) -> None:
    """Write text without newline translation so tests are platform-neutral."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _seed_home(testcase: unittest.TestCase):
    home = make_home(testcase, copy_sample=False)
    root = home.root
    _write_exact(
        root / "SOUL.md", "# 小满\n\n你记得旧暗号 Acorn。\n"
    )
    _write_exact(
        root / "MEMORY.md",
        "- 主人喜欢 Acorn 咖啡\n- 主人住在海边\n",
    )
    _write_exact(
        root / "memory" / "food.md",
        "## 食物\n\n- Acorn cookie\n- 抹茶\n",
    )
    _write_exact(root / "memory" / "empty-after.md", "Acorn only\n")
    _write_exact(root / "notes" / "wants.md", "想找 acorn 形状的砚台\n")
    _write_exact(
        root / "journal" / "2026-01-02.md",
        "今天聊了 ACORN。\n明天去海边。\n",
    )
    _write_exact(
        root / "conversation.jsonl",
        json.dumps({"role": "user", "content": "I like Acorn"}) + "\n"
        + json.dumps({"role": "assistant", "content": "Nice"}) + "\n",
    )
    return home


class ForgetCliTests(unittest.TestCase):
    def test_preview_lists_matches_and_modifies_nothing(self) -> None:
        home = _seed_home(self)
        before = snapshot_files(home.root)
        completed = _run_cli(
            ["forget", "acorn", "--home", str(home.root), "--lang", "en"]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        out = completed.stdout
        for path in (
            "MEMORY.md",
            "memory/food.md",
            "notes/wants.md",
            "journal/2026-01-02.md",
        ):
            self.assertIn(path, out)
        self.assertIn("line 1:", out)
        self.assertIn("Preview:", out)
        self.assertIn("--yes", out)
        self.assertIn("SOUL.md", out)
        self.assertIn("conversation.jsonl", out)
        self.assertIn("Warning:", out)
        self.assertEqual(snapshot_files(home.root), before)

    def test_yes_removes_matching_lines_across_stores(self) -> None:
        home = _seed_home(self)
        completed = _run_cli(
            [
                "forget",
                "acorn",
                "--home",
                str(home.root),
                "--lang",
                "en",
                "--yes",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Removed 5 line(s) from 5 file(s)", completed.stdout)
        self.assertIn("residual matches: 0", completed.stdout)

        memory_index = (home.root / "MEMORY.md").read_text(encoding="utf-8")
        self.assertNotIn("Acorn", memory_index)
        self.assertIn("主人住在海边", memory_index)

        food = (home.root / "memory" / "food.md").read_text(encoding="utf-8")
        self.assertNotIn("Acorn", food)
        self.assertIn("## 食物", food)
        self.assertIn("抹茶", food)

        wants = (home.root / "notes" / "wants.md").read_text(encoding="utf-8")
        self.assertNotIn("acorn", wants.lower())
        self.assertTrue((home.root / "notes" / "wants.md").exists())

        journal = (home.root / "journal" / "2026-01-02.md").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("ACORN", journal)
        self.assertIn("明天去海边", journal)
        self.assertTrue((home.root / "journal" / "2026-01-02.md").exists())

        # Empty memory/<topic>.md is deleted; MEMORY.md and the other stores stay.
        self.assertFalse((home.root / "memory" / "empty-after.md").exists())
        self.assertTrue((home.root / "MEMORY.md").exists())

    def test_case_insensitive_match(self) -> None:
        home = _seed_home(self)
        completed = _run_cli(
            [
                "forget",
                "ACORN",
                "--home",
                str(home.root),
                "--lang",
                "en",
                "--yes",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("residual matches: 0", completed.stdout)
        editable_text = ""
        for path in home.root.rglob("*.md"):
            if path.name == "SOUL.md":
                continue  # persona is never edited; verified separately
            editable_text += path.read_text(encoding="utf-8").lower()
        self.assertNotIn("acorn", editable_text)

    def test_empty_topic_deleted_while_empty_index_notes_journal_kept(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        _write_exact(root / "MEMORY.md", "acorn\n")
        _write_exact(root / "memory" / "only.md", "Acorn\n")
        _write_exact(root / "memory" / "spaces.md", "acorn\n   \n")
        _write_exact(root / "notes" / "only.md", "acorn")
        _write_exact(root / "journal" / "2026-01-03.md", "acorn\r\n")

        completed = _run_cli(
            [
                "forget",
                "acorn",
                "--home",
                str(root),
                "--lang",
                "en",
                "--yes",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("residual matches: 0", completed.stdout)
        self.assertIn("Removed 5 line(s) from 5 file(s)", completed.stdout)
        self.assertFalse((root / "memory" / "only.md").exists())
        self.assertFalse((root / "memory" / "spaces.md").exists())
        for rel in ("MEMORY.md", "notes/only.md", "journal/2026-01-03.md"):
            path = root / rel
            self.assertTrue(path.exists(), rel)
            self.assertEqual(path.read_bytes(), b"", rel)

    def test_soul_match_warned_and_untouched(self) -> None:
        home = _seed_home(self)
        soul_before = (home.root / "SOUL.md").read_bytes()
        for extra in ([], ["--yes"]):
            completed = _run_cli(
                [
                    "forget",
                    "acorn",
                    "--home",
                    str(home.root),
                    "--lang",
                    "en",
                    *extra,
                ]
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("SOUL.md", completed.stdout)
            self.assertIn("human-only", completed.stdout)
            self.assertIn("edited by hand", completed.stdout)
            self.assertEqual((home.root / "SOUL.md").read_bytes(), soul_before)

    def test_conversation_match_warned_and_untouched(self) -> None:
        home = _seed_home(self)
        root = home.root
        # No memory store matches; only the raw chat log does.
        _write_exact(root / "MEMORY.md", "- 主人住在海边\n")
        _write_exact(root / "memory" / "food.md", "- 抹茶\n")
        _write_exact(root / "notes" / "wants.md", "想要砚台\n")
        _write_exact(root / "journal" / "2026-01-02.md", "明天去海边。\n")
        (root / "memory" / "empty-after.md").unlink()
        soul_before = (root / "SOUL.md").read_bytes()
        conv_before = (root / "conversation.jsonl").read_bytes()
        for extra in ([], ["--yes"]):
            completed = _run_cli(
                [
                    "forget",
                    "acorn",
                    "--home",
                    str(root),
                    "--lang",
                    "en",
                    *extra,
                ]
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("No lines containing", completed.stdout)
            self.assertIn("conversation.jsonl", completed.stdout)
            self.assertIn("1 matching message(s)", completed.stdout)
            self.assertIn("not edited", completed.stdout)
            self.assertNotIn("Removed 0", completed.stdout)
            self.assertEqual((root / "SOUL.md").read_bytes(), soul_before)
            self.assertEqual(
                (root / "conversation.jsonl").read_bytes(), conv_before
            )

    def test_no_match_exits_zero_and_writes_nothing(self) -> None:
        home = _seed_home(self)
        before = snapshot_files(home.root)
        for extra in ([], ["--yes"]):
            completed = _run_cli(
                [
                    "forget",
                    "zzzzz",
                    "--home",
                    str(home.root),
                    "--lang",
                    "en",
                    *extra,
                ]
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("No lines containing", completed.stdout)
            self.assertNotIn("Removed 0", completed.stdout)
            self.assertEqual(snapshot_files(home.root), before)

    def test_empty_query_exits_two(self) -> None:
        home = _seed_home(self)
        before = snapshot_files(home.root)
        for query in ("   ", ""):
            completed = _run_cli(
                ["forget", query, "--home", str(home.root), "--lang", "en"]
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("must not be empty", completed.stderr)
        self.assertEqual(snapshot_files(home.root), before)

    def test_lang_en_output_is_english_and_zh_is_chinese(self) -> None:
        home = _seed_home(self)
        en = _run_cli(
            ["forget", "acorn", "--home", str(home.root), "--lang", "en"]
        )
        self.assertEqual(en.returncode, 0, en.stderr)
        self.assertIn("Preview:", en.stdout)
        self.assertIn("Warning:", en.stdout)
        self.assertNotIn("预览", en.stdout)
        self.assertNotIn("警告", en.stdout)

        zh = _run_cli(["forget", "acorn", "--home", str(home.root)])
        self.assertEqual(zh.returncode, 0, zh.stderr)
        self.assertIn("预览：", zh.stdout)
        self.assertIn("警告：", zh.stdout)
        self.assertNotIn("Preview:", zh.stdout)
        self.assertNotIn("Warning:", zh.stdout)

        zh_yes = _run_cli(
            ["forget", "acorn", "--home", str(home.root), "--yes"]
        )
        self.assertEqual(zh_yes.returncode, 0, zh_yes.stderr)
        self.assertIn("残留匹配：0", zh_yes.stdout)
        self.assertNotIn("residual matches:", zh_yes.stdout)

    def test_preserves_line_endings_and_missing_final_newline(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        memory_before = b"- keep\r\n- acorn\r\n- tail"
        _write_exact(root / "MEMORY.md", memory_before.decode("utf-8"))
        _write_exact(root / "memory" / "food.md", "- keep\r\n- acorn\r\n")
        _write_exact(root / "notes" / "wants.md", "acorn\r\nkeep no newline")
        _write_exact(root / "journal" / "2026-01-02.md", "acorn\nkeep\n")

        completed = _run_cli(
            [
                "forget",
                "acorn",
                "--home",
                str(root),
                "--lang",
                "en",
                "--yes",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            (root / "MEMORY.md").read_bytes(), b"- keep\r\n- tail"
        )
        self.assertEqual(
            (root / "memory" / "food.md").read_bytes(), b"- keep\r\n"
        )
        self.assertEqual(
            (root / "notes" / "wants.md").read_bytes(), b"keep no newline"
        )
        self.assertEqual(
            (root / "journal" / "2026-01-02.md").read_bytes(), b"keep\n"
        )

    def test_query_is_literal_not_regex(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        _write_exact(
            root / "MEMORY.md", "- abc\n- a.c literal\n- axc\n"
        )
        completed = _run_cli(
            ["forget", "a.c", "--home", str(root), "--lang", "en", "--yes"]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        memory_index = (root / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("abc", memory_index)
        self.assertIn("axc", memory_index)
        self.assertNotIn("a.c literal", memory_index)

    def test_uppercase_md_extension_is_scanned_and_forgotten(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        _write_exact(root / "MEMORY.md", "- 主人住在海边\n")
        _write_exact(
            root / "memory" / "People.MD",
            "## People\n\n- Acorn with Lin\n- 抹茶\n",
        )
        preview = _run_cli(
            ["forget", "acorn", "--home", str(root), "--lang", "en"]
        )
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("memory/People.MD", preview.stdout)
        self.assertIn("Preview: 1 matching line(s) in 1 file(s)", preview.stdout)

        completed = _run_cli(
            ["forget", "acorn", "--home", str(root), "--lang", "en", "--yes"]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Removed 1 line(s) from 1 file(s)", completed.stdout)
        self.assertIn("residual matches: 0", completed.stdout)
        text = (root / "memory" / "People.MD").read_text(encoding="utf-8")
        self.assertNotIn("Acorn", text)
        self.assertIn("抹茶", text)

    def test_yes_preserves_non_utf8_bytes_on_untouched_lines(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        gbk = "gbk"
        kept = "# 主题\n".encode(gbk) + "其他中文行要保住\n".encode(gbk)
        (root / "memory").mkdir()
        (root / "memory" / "gbk.md").write_bytes(
            kept + b"- 2026-01-01 acorn\n"
        )
        preview = _run_cli(
            ["forget", "acorn", "--home", str(root), "--lang", "en"]
        )
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("memory/gbk.md", preview.stdout)

        completed = _run_cli(
            ["forget", "acorn", "--home", str(root), "--lang", "en", "--yes"]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("residual matches: 0", completed.stdout)
        self.assertEqual((root / "memory" / "gbk.md").read_bytes(), kept)


if __name__ == "__main__":
    unittest.main()
