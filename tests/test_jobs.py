from __future__ import annotations

import threading

from app.db import Database
from app.jobs import JobManager


def test_scan_submit_respects_limit(tmp_path):
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    manager = JobManager(db, max_workers=2)
    gate = threading.Event()

    def run(progress, cancel):
        gate.wait(5)

    first = manager.submit("scan", run, limit=1)
    second = manager.submit("scan", run, limit=1)
    assert first is not None
    assert second is None

    gate.set()
    manager.executor.shutdown(wait=True)
    db.close()
