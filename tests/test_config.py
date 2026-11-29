from __future__ import annotations

from app.config import Settings


def test_max_parallel_scans_bounds(tmp_path):
    base = {"settings_version": 5, "max_parallel_scans": 99}
    settings = Settings(str(tmp_path / "c.json"), base, apply_env=False)
    assert settings.data["max_parallel_scans"] == 10

    settings = Settings(
        str(tmp_path / "c.json"), {**base, "max_parallel_scans": 0}, apply_env=False
    )
    assert settings.data["max_parallel_scans"] == 1

    settings = Settings(
        str(tmp_path / "c.json"), {**base, "max_parallel_scans": "bad"}, apply_env=False
    )
    assert settings.data["max_parallel_scans"] == 5
