"""Shared helpers for the offline test suite."""

from __future__ import annotations

import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from companion_memory import memory

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_HOME = REPO_ROOT / "bot_home"


def new_temp_dir(testcase: unittest.TestCase) -> Path:
    """Create a temporary directory with ordinary inherited permissions.

    ``tempfile.mkdtemp`` uses mode 0o700, which on Python 3.12 for Windows
    installs a restrictive DACL that some sandboxed tokens cannot write into.
    A plain ``mkdir`` keeps normal inherited permissions on every platform.
    """
    base = Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        candidate = base / f"cmk-test-{uuid.uuid4().hex[:12]}"
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        testcase.addCleanup(shutil.rmtree, candidate, True)
        return candidate
    raise RuntimeError("could not create a temporary test directory")


def make_home(testcase: unittest.TestCase, *, copy_sample: bool = True) -> memory.BotHome:
    """Create a temporary bot_home, optionally seeded from the sample home."""
    root_base = new_temp_dir(testcase)
    root = root_base / "bot_home"
    if copy_sample:
        shutil.copytree(SAMPLE_HOME, root)
    else:
        root.mkdir(parents=True)
    return memory.BotHome(root)


def snapshot_files(root: Path) -> dict[str, bytes]:
    """Return every file under root as relative-posix-path -> bytes."""
    result: dict[str, bytes] = {}
    if not root.exists():
        return result
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            result[rel] = path.read_bytes()
    return result
