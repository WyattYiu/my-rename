"""Run browser-logic regressions with Node's built-in test runner (no npm packages)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


def test_web_match_and_version_regressions():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed; skipping standalone web regression tests")
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [node, "--test", "tests/web_regressions.test.js"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
