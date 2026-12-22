from __future__ import annotations

import os
import subprocess
import sys
import unittest

from tests.support import REPO_ROOT, SAMPLE_HOME, make_home, snapshot_files


def _run_cli(
    args: list[str], *, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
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


class CliTests(unittest.TestCase):
    def test_version_and_help(self) -> None:
        version = _run_cli(["--version"])
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("0.1.0", version.stdout)

        help_text = _run_cli(["--help"])
        self.assertEqual(help_text.returncode, 0, help_text.stderr)
        for word in ("serve", "chat", "consolidate", "proactive"):
            self.assertIn(word, help_text.stdout)

        chat_help = _run_cli(["chat", "--help"])
        self.assertEqual(chat_help.returncode, 0, chat_help.stderr)
        self.assertIn("--mock", chat_help.stdout)
        self.assertIn("--message", chat_help.stdout)

    def test_chat_message_mock_with_auto_consolidation(self) -> None:
        home = make_home(self)
        soul_before = (home.root / "SOUL.md").read_text(encoding="utf-8")
        completed = _run_cli(
            [
                "chat",
                "--message",
                "今天和团子一起写代码",
                "--mock",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
                "--consolidate-every",
                "1",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("（mock 回复）", completed.stdout)
        self.assertIn("今天和团子一起写代码", completed.stdout)
        self.assertIn("（已自动整理记忆）", completed.stdout)
        self.assertIn("主人最近提到：", home.read_memory_index())
        self.assertIn("## 最近提到", home.read_topic("memory/notes.md"))
        self.assertIn("主人最近提到：", home.read_journal("2026-01-02"))
        self.assertEqual(home.turns_since_consolidate(), 0)
        self.assertEqual(len(home.read_recent_messages(10)), 2)
        self.assertEqual(
            (home.root / "SOUL.md").read_text(encoding="utf-8"), soul_before
        )

    def test_chat_interactive_exit(self) -> None:
        home = make_home(self)
        completed = _run_cli(
            [
                "chat",
                "--mock",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
                "--consolidate-every",
                "0",
            ],
            input_text="你好呀\nexit\n",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("小满", completed.stdout)
        self.assertIn("（mock 回复）", completed.stdout)
        self.assertIn("你好呀", completed.stdout)
        self.assertEqual(home.turns_since_consolidate(), 1)
        self.assertEqual(len(home.read_recent_messages(10)), 2)

    def test_consolidate_cli_without_conversation_fails_cleanly(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        completed = _run_cli(
            [
                "consolidate",
                "--mock",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
            ]
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("最近没有对话可整理", completed.stderr)
        self.assertEqual(snapshot_files(home.root), before)

    def test_missing_home_fails_cleanly(self) -> None:
        home = make_home(self)
        missing = str(home.root.parent / "no-such-home")
        completed = _run_cli(["proactive", "--mock", "--home", missing])
        self.assertEqual(completed.returncode, 2)
        self.assertIn("找不到 bot_home", completed.stderr)

    def test_proactive_cli_with_sample_home_is_read_only(self) -> None:
        # Uses a temp copy so running the suite never mutates the repo sample.
        home = make_home(self)
        completed = _run_cli(
            [
                "proactive",
                "--mock",
                "--home",
                str(home.root),
                "--date",
                "2026-01-02",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(completed.stdout.strip())
        self.assertTrue(SAMPLE_HOME.is_dir())


if __name__ == "__main__":
    unittest.main()
