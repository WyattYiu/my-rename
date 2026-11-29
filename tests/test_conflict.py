"""Conflict policy tests for apply_plan (local mode)."""
from __future__ import annotations

import os

import pytest

from app.db import Database
from app.renamer import apply_plan


def _make_plan(source: str, target: str) -> dict:
    return {
        "id": "test-plan",
        "ops": [{
            "kind": "file", "source": source, "target": target,
            "status": "conflict", "reason": "目标名称已存在",
            "size": 0, "owner": source, "mode": "inplace",
            "create_dirs": [], "backend": "local",
        }],
        "summary": {"total": 1, "ok": 0, "same": 0, "conflict": 1,
                    "missing": 0, "unsafe": 0, "files": 1,
                    "sidecars": 0, "folders": 0},
        "warnings": [],
    }


@pytest.fixture()
def conflict_env(tmp_path):
    db = Database(str(tmp_path / "test.db"))
    db.init()
    src = tmp_path / "movie.mkv"
    src.write_bytes(b"NEW-CONTENT")
    dst = tmp_path / "existing.mkv"
    dst.write_bytes(b"OLD-CONTENT")
    return db, str(src), str(dst)


def test_conflict_overwrite_replaces_target(conflict_env):
    db, src, dst = conflict_env
    plan = _make_plan(src, dst)
    result = apply_plan(
        plan, db, dry_run=False, confirm=True,
        conflict_policies={src: "overwrite"},
    )
    assert result["summary"]["renamed"] == 1
    row = result["results"][0]
    assert row["result"] == "renamed"
    assert "未备份" in row["error"]
    assert not os.path.exists(src)
    with open(dst, "rb") as handle:
        assert handle.read() == b"NEW-CONTENT"


def test_conflict_rename_keeps_both(conflict_env):
    db, src, dst = conflict_env
    plan = _make_plan(src, dst)
    result = apply_plan(
        plan, db, dry_run=False, confirm=True,
        conflict_policies={src: "rename"},
    )
    assert result["summary"]["renamed"] == 1
    row = result["results"][0]
    assert row["result"] == "renamed"
    alt = os.path.join(os.path.dirname(dst), "existing (1).mkv")
    assert row["target"] == alt
    assert os.path.exists(alt)
    with open(dst, "rb") as handle:
        assert handle.read() == b"OLD-CONTENT"  # 原目标不受影响


def test_conflict_skip_without_policy(conflict_env):
    db, src, dst = conflict_env
    plan = _make_plan(src, dst)
    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["results"][0]["result"] == "skipped"
    assert os.path.exists(src) and os.path.exists(dst)


def test_conflict_dry_run_touches_nothing(conflict_env):
    db, src, dst = conflict_env
    plan = _make_plan(src, dst)
    result = apply_plan(
        plan, db, dry_run=True,
        conflict_policies={src: "overwrite"},
    )
    row = result["results"][0]
    assert row["result"] == "would_rename"
    assert os.path.exists(src) and os.path.exists(dst)
    with open(dst, "rb") as handle:
        assert handle.read() == b"OLD-CONTENT"
