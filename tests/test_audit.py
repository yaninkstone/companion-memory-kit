from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from companion_memory import audit, memory
from tests.support import (
    REPO_ROOT,
    make_home,
    new_temp_dir,
    snapshot_files,
)


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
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


def _write(home: Path, rel: str, text: str) -> None:
    target = home / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="")


def _clean_home(testcase: unittest.TestCase) -> Path:
    root = new_temp_dir(testcase) / "bot_home"
    root.mkdir()
    _write(root, "SOUL.md", "# 小满\n\nYou are 小满, a companion.\n")
    _write(
        root,
        "MEMORY.md",
        "# Memory index\n\n"
        "- 2026-01-03 Name is Lin (details: memory/people.md)\n",
    )
    _write(root, "memory/people.md", "# People\n\n## 2026-01-03 — Lin\n\n- Name: Lin.\n")
    _write(root, "journal/2026-01-03.md", "# 2026-01-03\n\n- Said hello.\n")
    _write(root, "notes/wants.md", "# Wants\n\n- Learn to cook.\n")
    return root


class AuditTests(unittest.TestCase):
    def test_clean_home(self) -> None:
        root = _clean_home(self)
        result = audit.audit_home(memory.BotHome(root), lang="en")
        self.assertEqual(result.issues, [])
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.warnings, 0)
        self.assertEqual(result.files_scanned, 5)

        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("未发现问题", completed.stdout)
        self.assertIn("扫描 5 个文件", completed.stdout)

        english = _run_cli(["audit", "--home", str(root), "--lang", "en"])
        self.assertEqual(english.returncode, 0, english.stderr)
        self.assertIn("No issues found", english.stdout)
        self.assertIn("Memory home audit:", english.stdout)

    def test_missing_required_file_is_error(self) -> None:
        root = _clean_home(self)
        (root / "SOUL.md").unlink()
        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 1)
        self.assertIn("missing-file", completed.stdout)
        self.assertIn("SOUL.md", completed.stdout)

    def test_broken_and_unsafe_pointers(self) -> None:
        root = _clean_home(self)
        _write(
            root,
            "MEMORY.md",
            "# Memory index\n\n"
            "- 2026-01-03 Name is Lin (details: memory/people.md)\n"
            "- 2026-01-04 Broken (details: memory/nope.md)\n"
            "- 2026-01-05 Escape (details: memory/../SOUL.md)\n",
        )
        result = audit.audit_home(memory.BotHome(root), lang="en")
        broken = [i for i in result.issues if i.code == "broken-pointer"]
        unsafe = [i for i in result.issues if i.code == "unsafe-pointer"]
        self.assertEqual(len(broken), 1)
        self.assertEqual(broken[0].severity, "error")
        self.assertEqual(broken[0].path, "MEMORY.md")
        self.assertEqual(broken[0].line, 4)
        self.assertIn("memory/nope.md", broken[0].message)
        self.assertEqual(len(unsafe), 1)
        self.assertEqual(unsafe[0].line, 5)
        self.assertIn("memory/../SOUL.md", unsafe[0].message)

        completed = _run_cli(["audit", "--home", str(root), "--json"])
        self.assertEqual(completed.returncode, 1)
        payload = json.loads(completed.stdout)
        codes = {issue["code"] for issue in payload["issues"]}
        self.assertIn("broken-pointer", codes)
        self.assertIn("unsafe-pointer", codes)

    def test_pointer_checks_are_index_only(self) -> None:
        root = _clean_home(self)
        _write(
            root,
            "notes/guide.md",
            "# Guide\n\nExample paths: `memory/work.md`, "
            "`journal/YYYY-MM-DD.md`.\n",
        )
        result = audit.audit_home(memory.BotHome(root), lang="en")
        self.assertEqual(result.errors, 0)

    def test_duplicate_index_line_is_error(self) -> None:
        root = _clean_home(self)
        _write(
            root,
            "MEMORY.md",
            "# Memory index\n\n"
            "- 2026-01-03 Name is Lin (details: memory/people.md)\n"
            "- 2026-01-03 name is lin (details: memory/people.md)\n",
        )
        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 1)
        self.assertIn("duplicate-index-line", completed.stdout)

    def test_undated_index_line_is_warning_not_failure(self) -> None:
        root = _clean_home(self)
        _write(
            root,
            "MEMORY.md",
            "# Memory index\n\n"
            "- 2026-01-03 Name is Lin (details: memory/people.md)\n"
            "- No date fact (details: memory/people.md)\n",
        )
        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("undated-index-line", completed.stdout)

        strict = _run_cli(["audit", "--home", str(root), "--strict"])
        self.assertEqual(strict.returncode, 1)

    def test_file_warnings_and_read_only(self) -> None:
        root = _clean_home(self)
        _write(root, "memory/empty.md", "")
        _write(root, "memory/people.md", "# People\n\n- Name: Lin.\n")
        _write(root, "memory/orphan.md", "# Orphan\n\n- Nothing points here.\n")
        _write(root, "journal/not-a-date.md", "# Undated\n\n- Entry.\n")
        _write(root, "notes/big.md", "x" * (memory.MAX_FILE_CHARS + 1))
        before = snapshot_files(root)

        result = audit.audit_home(memory.BotHome(root), lang="en")
        codes = {issue.code for issue in result.issues}
        for code in (
            "empty-file",
            "orphan-topic",
            "bad-journal-name",
            "oversized-file",
        ):
            self.assertIn(code, codes)
        self.assertEqual(result.errors, 0)
        self.assertGreater(result.warnings, 0)
        self.assertEqual(snapshot_files(root), before)

        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        strict = _run_cli(["audit", "--home", str(root), "--strict"])
        self.assertEqual(strict.returncode, 1)
        self.assertEqual(snapshot_files(root), before)

    def test_sample_bot_home_has_no_errors(self) -> None:
        home = make_home(self)
        result = audit.audit_home(home, lang="en")
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.issues, [])
        completed = _run_cli(["audit", "--home", str(home.root)])
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_json_output_shape(self) -> None:
        root = _clean_home(self)
        (root / "SOUL.md").unlink()
        completed = _run_cli(["audit", "--home", str(root), "--json"])
        self.assertEqual(completed.returncode, 1)
        payload = json.loads(completed.stdout)
        self.assertEqual(
            set(payload),
            {"home", "files_scanned", "errors", "warnings", "issues"},
        )
        self.assertEqual(payload["errors"], 1)
        self.assertEqual(payload["warnings"], 0)
        issue = payload["issues"][0]
        self.assertEqual(
            set(issue),
            {"severity", "code", "file", "line", "message"},
        )
        self.assertEqual(issue["code"], "missing-file")
        self.assertEqual(issue["file"], "SOUL.md")
        self.assertIsNone(issue["line"])
        self.assertEqual(issue["severity"], "error")

    def test_audit_help_and_missing_home(self) -> None:
        help_text = _run_cli(["audit", "--help"])
        self.assertEqual(help_text.returncode, 0, help_text.stderr)
        self.assertIn("--json", help_text.stdout)
        self.assertIn("--strict", help_text.stdout)

        missing = _run_cli(["audit", "--home", "no-such-home-dir"])
        self.assertEqual(missing.returncode, 2)
        self.assertIn("找不到 bot_home", missing.stderr)

    def test_template_scaffold_audits_clean(self) -> None:
        home = make_home(self, copy_sample=False)
        root = home.root
        for dirname in ("memory", "notes", "journal"):
            (root / dirname).mkdir()
        templates = REPO_ROOT / "skills" / "companion-memory-kit" / "templates"
        for name in ("SOUL.md", "MEMORY.md"):
            (root / name).write_bytes((templates / name).read_bytes())
        before = snapshot_files(root)

        result = audit.audit_home(home, lang="en")
        self.assertEqual(result.issues, [])
        self.assertEqual(result.files_scanned, 2)
        self.assertEqual(snapshot_files(root), before)

        completed = _run_cli(["audit", "--home", str(root)])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("未发现问题", completed.stdout)
        self.assertEqual(snapshot_files(root), before)

    def test_unicode_pointer_paths(self) -> None:
        root = _clean_home(self)
        _write(root, "memory/猫.md", "# 猫\n\n- 团子\n")
        _write(
            root,
            "MEMORY.md",
            "# 记忆索引\n\n"
            "- 2026-01-05 工作（详见 memory/people.md）\n"
            "- 2026-01-05 猫（详见 memory/猫.md，谢谢）\n"
            "- 2026-01-05 旧文件（详见 memory/不存在.md）\n",
        )
        result = audit.audit_home(memory.BotHome(root), lang="zh")
        broken = [i for i in result.issues if i.code == "broken-pointer"]
        orphans = [i for i in result.issues if i.code == "orphan-topic"]
        self.assertEqual(len(broken), 1)
        self.assertIn("memory/不存在.md", broken[0].message)
        self.assertEqual(orphans, [])
        self.assertEqual(result.errors, 1)
        self.assertEqual(result.warnings, 0)

    def test_uppercase_md_extension_is_recognized_in_pointers(self) -> None:
        root = _clean_home(self)
        _write(root, "memory/People.MD", "# People\n\n- A friend\n")
        _write(
            root,
            "MEMORY.md",
            "# 记忆索引\n\n"
            "- 2026-01-05 人（详见 memory/People.MD）\n"
            "- 2026-01-05 缺（详见 memory/Missing.MD）\n",
        )
        result = audit.audit_home(memory.BotHome(root), lang="zh")
        broken = [i for i in result.issues if i.code == "broken-pointer"]
        orphans = [i for i in result.issues if i.code == "orphan-topic"]
        self.assertEqual(len(broken), 1)
        self.assertIn("memory/Missing.MD", broken[0].message)
        self.assertEqual(orphans, [])


if __name__ == "__main__":
    unittest.main()
