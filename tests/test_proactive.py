from __future__ import annotations

import os
import subprocess
import sys
import unittest
from datetime import date
from unittest import mock

from companion_memory import proactive
from companion_memory.llm import LLMError

from tests.support import REPO_ROOT, make_home, snapshot_files

FIXED_DAY = date(2026, 1, 2)
WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


class ProactiveTests(unittest.TestCase):
    def test_mock_greeting_is_deterministic_and_read_only(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        first = proactive.generate_proactive(home, mock=True, today=FIXED_DAY)
        second = proactive.generate_proactive(home, mock=True, today=FIXED_DAY)
        self.assertEqual(first, second)
        self.assertIn("2026-01-02", first)
        self.assertIn("像素风解谜游戏", first)
        self.assertIn("阿澈", first)
        self.assertNotIn("\n", first)
        self.assertEqual(snapshot_files(home.root), before)

    def test_prompt_includes_persona_memory_wants_journal_and_date(self) -> None:
        home = make_home(self)
        day = date(2026, 3, 14)
        messages = proactive.build_proactive_messages(home, day=day)
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        system = messages[0]["content"]
        user = messages[1]["content"]
        self.assertIn("# 小满", system)
        self.assertIn("团子", system)
        self.assertIn("memory/notes.md", system)
        self.assertIn("【notes/wants.md", system)
        self.assertIn("想要与近况", system)
        self.assertIn("2026-01-01", system)
        self.assertIn("主动给对方发一条简短问候", system)
        self.assertIn("主动问候", user)
        self.assertIn("2026-03-14", user)
        self.assertIn(WEEKDAYS[day.weekday()], user)

    def test_mock_greeting_works_without_memory(self) -> None:
        home = make_home(self, copy_sample=False)
        before = snapshot_files(home.root)
        greeting = proactive.generate_proactive(
            home, mock=True, today=FIXED_DAY
        )
        self.assertIn("2026-01-02", greeting)
        self.assertNotIn("\n", greeting)
        self.assertEqual(snapshot_files(home.root), before)

    def test_mock_greeting_can_be_rendered_without_snippet(self) -> None:
        home = make_home(self, copy_sample=False)
        (home.root / "SOUL.md").write_text("# 小满\n", encoding="utf-8")
        greeting = proactive.generate_proactive(
            home, mock=True, today=FIXED_DAY
        )
        self.assertIn("2026-01-02", greeting)
        self.assertIn("最近怎么样", greeting)

    def test_patched_llm_output_is_normalized_to_one_line(self) -> None:
        home = make_home(self)
        with mock.patch(
            "companion_memory.proactive.complete",
            return_value="  你好\n世界  ",
        ) as mocked:
            greeting = proactive.generate_proactive(
                home, mock=False, today=FIXED_DAY
            )
        self.assertEqual(greeting, "你好 世界")
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.kwargs["mock_kind"], "proactive")
        messages = mocked.call_args.args[0]
        self.assertIn("# 小满", messages[0]["content"])

    def test_empty_llm_output_raises(self) -> None:
        home = make_home(self)
        with mock.patch(
            "companion_memory.proactive.complete", return_value="   "
        ):
            with self.assertRaises(LLMError):
                proactive.generate_proactive(home, mock=False, today=FIXED_DAY)

    def test_cli_proactive_mock(self) -> None:
        home = make_home(self)
        before = snapshot_files(home.root)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "companion_memory",
                "proactive",
                "--mock",
                "--date",
                "2026-01-02",
                "--home",
                str(home.root),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = proactive.generate_proactive(
            home, mock=True, today=FIXED_DAY
        )
        self.assertEqual(completed.stdout.strip(), expected)
        self.assertEqual(snapshot_files(home.root), before)

    def test_cli_proactive_rejects_bad_date(self) -> None:
        home = make_home(self)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "companion_memory",
                "proactive",
                "--mock",
                "--date",
                "2026/01/02",
                "--home",
                str(home.root),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--date", completed.stderr)


if __name__ == "__main__":
    unittest.main()
