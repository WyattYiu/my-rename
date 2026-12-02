"""SQLite persistence: jobs, probe cache, TMDB cache and rename history."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    result TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS probe_cache (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    versions TEXT NOT NULL,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cache (
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    data TEXT NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (namespace, key)
);
CREATE TABLE IF NOT EXISTS path_overrides (
    path TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS match_aliases (
    title TEXT NOT NULL,
    year INTEGER NOT NULL DEFAULT 0,
    media_type TEXT NOT NULL,
    tmdb_id INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (title, year, media_type)
);
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'done',
    summary TEXT NOT NULL DEFAULT '{}',
    undone_at REAL
);
CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    created_dirs TEXT NOT NULL DEFAULT '[]',
    backend TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_operations_batch ON operations(batch_id);
CREATE INDEX IF NOT EXISTS idx_operations_batch_seq ON operations(batch_id, seq);
CREATE UNIQUE INDEX IF NOT EXISTS idx_operations_batch_seq_unique ON operations(batch_id, seq);
CREATE INDEX IF NOT EXISTS idx_operations_status ON operations(status);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_kind_created ON jobs(kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_batches_created ON batches(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_probe_updated ON probe_cache(updated_at);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._local = threading.local()
        folder = os.path.dirname(os.path.abspath(path))
        if folder:
            os.makedirs(folder, exist_ok=True)

    # ------------------------------------------------------------------
    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA cache_size=-32000")
            conn.execute("PRAGMA temp_store=MEMORY")
            self._local.conn = conn
        return conn

    def init(self) -> None:
        conn = self.connection()
        conn.executescript(SCHEMA)
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(operations)").fetchall()
        }
        if "created_dirs" not in columns:
            conn.execute(
                "ALTER TABLE operations ADD COLUMN created_dirs TEXT NOT NULL DEFAULT '[]'"
            )
        if "backend" not in columns:
            conn.execute(
                "ALTER TABLE operations ADD COLUMN backend TEXT NOT NULL DEFAULT ''"
            )
        job_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        if "meta" not in job_columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'")
        conn.commit()
        conn.execute("PRAGMA optimize")

    def delete_expired_cache(self) -> int:
        conn = self.connection()
        cur = conn.execute("DELETE FROM cache WHERE expires_at < ?", (time.time(),))
        conn.commit()
        return int(cur.rowcount or 0)

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ------------------------------------------------------------------
    # jobs
    # ------------------------------------------------------------------
    def upsert_job(
        self,
        job_id: str,
        *,
        kind: str,
        status: str,
        total: int = 0,
        done: int = 0,
        message: str = "",
        error: str = "",
        result: Any = None,
        created_at: float | None = None,
        updated_at: float | None = None,
    ) -> None:
        now = time.time()
        created = created_at or now
        updated = updated_at or now
        result_json = _json(result) if result is not None else None
        conn = self.connection()
        if result_json is None:
            conn.execute(
                """INSERT INTO jobs (id, kind, status, total, done, message, error, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     status=excluded.status, total=excluded.total, done=excluded.done,
                     message=excluded.message, error=excluded.error, updated_at=excluded.updated_at""",
                (job_id, kind, status, total, done, message, error, created, updated),
            )
        else:
            conn.execute(
                """INSERT INTO jobs (id, kind, status, total, done, message, error, result, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     status=excluded.status, total=excluded.total, done=excluded.done,
                     message=excluded.message, error=excluded.error, result=excluded.result,
                     updated_at=excluded.updated_at""",
                (job_id, kind, status, total, done, message, error, result_json, created, updated),
            )
        conn.commit()

    def scan_job_results(self) -> list[tuple[str, dict]]:
        """All persisted scan-job results (for post-restart undo writeback)."""
        conn = self.connection()
        rows = conn.execute(
            "SELECT id, result FROM jobs WHERE kind='scan' AND status='done' AND result IS NOT NULL"
        ).fetchall()
        out: list[tuple[str, dict]] = []
        for job_id, result_json in rows:
            try:
                data = json.loads(result_json)
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict):
                out.append((str(job_id), data))
        return out

    def save_job_result(self, job_id: str, result: dict) -> None:
        conn = self.connection()
        conn.execute(
            "UPDATE jobs SET result=?, updated_at=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False), time.time(), str(job_id)),
        )
        conn.commit()

    def set_job_meta(self, job_id: str, meta: dict) -> None:
        conn = self.connection()
        conn.execute(
            "UPDATE jobs SET meta=?, updated_at=? WHERE id=?",
            (_json(meta), time.time(), job_id),
        )
        conn.commit()

    def get_job(self, job_id: str, include_result: bool = True) -> dict | None:
        row = self.connection().execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        if include_result:
            data["result"] = json.loads(data["result"]) if data.get("result") else None
        else:
            data.pop("result", None)
        try:
            data["meta"] = json.loads(data.get("meta") or "{}")
        except json.JSONDecodeError:
            data["meta"] = {}
        return data

    def list_jobs(self, limit: int = 20) -> list[dict]:
        rows = self.connection().execute(
            """SELECT id, kind, status, total, done, message, error, created_at, updated_at, meta
               FROM jobs ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        values = []
        for row in rows:
            item = dict(row)
            try:
                item["meta"] = json.loads(item.get("meta") or "{}")
            except json.JSONDecodeError:
                item["meta"] = {}
            values.append(item)
        return values

    def mark_stale_jobs(self) -> None:
        conn = self.connection()
        conn.execute(
            """UPDATE jobs SET status='error', error='服务重启，任务已中断', updated_at=?
               WHERE status IN ('queued', 'running')""",
            (time.time(),),
        )
        conn.commit()

    def delete_old_jobs(self, days: int = 90) -> None:
        self.delete_old_data(days)

    def delete_old_data(self, days: int = 90) -> None:
        """Keep jobs, rename history and probe cache for the last N days only."""
        cutoff = time.time() - max(1, int(days)) * 86400
        conn = self.connection()
        try:
            conn.execute(
                "DELETE FROM operations WHERE batch_id IN (SELECT id FROM batches WHERE created_at < ?)",
                (cutoff,),
            )
            conn.execute("DELETE FROM batches WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM probe_cache WHERE updated_at < ?", (cutoff,))
            conn.execute("DELETE FROM operations WHERE batch_id NOT IN (SELECT id FROM batches)")
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    # ------------------------------------------------------------------
    # probe cache
    # ------------------------------------------------------------------
    def get_probe(
        self, path: str, size: int, mtime: float, versions: dict
    ) -> dict | None:
        row = self.connection().execute(
            "SELECT size, mtime, versions, data FROM probe_cache WHERE path = ?", (path,)
        ).fetchone()
        if not row:
            return None
        if int(row["size"]) != int(size) or abs(float(row["mtime"]) - float(mtime)) > 1e-6:
            return None
        try:
            stored_versions = json.loads(row["versions"])
        except json.JSONDecodeError:
            return None
        if stored_versions != versions:
            return None
        try:
            data = json.loads(row["data"])
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        data["cached"] = True
        return data

    def set_probe(
        self, path: str, size: int, mtime: float, versions: dict, data: dict
    ) -> None:
        conn = self.connection()
        conn.execute(
            """INSERT INTO probe_cache (path, size, mtime, versions, data, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(path) DO UPDATE SET
                 size=excluded.size, mtime=excluded.mtime, versions=excluded.versions,
                 data=excluded.data, updated_at=excluded.updated_at""",
            (path, int(size), float(mtime), _json(versions), _json(data), time.time()),
        )
        conn.commit()

    def delete_scan_jobs(self, root: str, *, keep_active: bool = True) -> int:
        """Delete stored scan jobs for a root (and their retained results)."""
        conn = self.connection()
        rows = conn.execute("SELECT id, status, meta FROM jobs WHERE kind = 'scan'").fetchall()
        ids: list[str] = []
        for row in rows:
            try:
                meta = json.loads(row["meta"] or "{}")
            except json.JSONDecodeError:
                meta = {}
            if meta.get("root") != root:
                continue
            if keep_active and row["status"] in ("queued", "running"):
                continue
            ids.append(row["id"])
        if not ids:
            return 0
        conn.executemany("DELETE FROM jobs WHERE id = ?", [(job_id,) for job_id in ids])
        conn.commit()
        return len(ids)

    def delete_probe_cache_prefix(self, prefix: str) -> int:
        base = (prefix or "").rstrip("/")
        if not base:
            return 0
        escaped = base.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conn = self.connection()
        cursor = conn.execute(
            "DELETE FROM probe_cache WHERE path = ? OR path LIKE ? ESCAPE '\\'",
            (base, escaped + "/%"),
        )
        conn.commit()
        return int(cursor.rowcount or 0)

    def clear_probe_cache(self) -> None:
        conn = self.connection()
        conn.execute("DELETE FROM probe_cache")
        conn.commit()

    def clear_all_caches(self) -> None:
        conn = self.connection()
        conn.execute("DELETE FROM probe_cache")
        conn.execute("DELETE FROM cache")
        conn.commit()

    def probe_cache_count(self) -> int:
        row = self.connection().execute("SELECT COUNT(*) AS c FROM probe_cache").fetchone()
        return int(row["c"]) if row else 0

    # ------------------------------------------------------------------
    # Manual matching rules shared by every browser using this instance.
    # ------------------------------------------------------------------
    def list_overrides(self) -> dict[str, dict]:
        rows = self.connection().execute(
            "SELECT path, data FROM path_overrides ORDER BY updated_at"
        ).fetchall()
        result: dict[str, dict] = {}
        for row in rows:
            try:
                value = json.loads(row["data"])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                result[str(row["path"])] = value
        return result

    def replace_overrides(self, values: dict[str, dict]) -> None:
        from .tmdb import _normalize_title

        now = time.time()
        conn = self.connection()
        try:
            conn.execute("DELETE FROM path_overrides")
            conn.executemany(
                "INSERT INTO path_overrides (path, data, updated_at) VALUES (?, ?, ?)",
                [(path, _json(value), now) for path, value in values.items()],
            )
            aliases = []
            for value in values.values():
                title = _normalize_title(str(value.get("source_title") or ""))
                tmdb_id = value.get("tmdb_id")
                media_type = str(value.get("media_type") or "")
                try:
                    year = int(value.get("year") or 0)
                    tmdb_id = int(tmdb_id)
                except (TypeError, ValueError):
                    continue
                if title and year > 0 and tmdb_id > 0 and media_type in ("movie", "tv"):
                    aliases.append((title, year, media_type, tmdb_id, now))
            conn.executemany(
                """INSERT INTO match_aliases (title, year, media_type, tmdb_id, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(title, year, media_type) DO UPDATE SET
                     tmdb_id=excluded.tmdb_id, updated_at=excluded.updated_at""",
                aliases,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def match_alias(self, title: str, year: int | None, media_type: str) -> int | None:
        from .tmdb import _normalize_title

        normalized = _normalize_title(title)
        if not normalized or not year:
            return None
        row = self.connection().execute(
            """SELECT tmdb_id FROM match_aliases
               WHERE title=? AND year=? AND media_type=?""",
            (normalized, int(year), media_type),
        ).fetchone()
        return int(row["tmdb_id"]) if row else None

    # ------------------------------------------------------------------
    # generic cache (TMDB)
    # ------------------------------------------------------------------
    def cache_get(self, namespace: str, key: str) -> Any | None:
        row = self.connection().execute(
            "SELECT data, expires_at FROM cache WHERE namespace=? AND key=?",
            (namespace, key),
        ).fetchone()
        if not row:
            return None
        if row["expires_at"] < time.time():
            return None
        try:
            return json.loads(row["data"])
        except json.JSONDecodeError:
            return None

    def cache_set(self, namespace: str, key: str, data: Any, ttl: float) -> None:
        conn = self.connection()
        conn.execute(
            """INSERT INTO cache (namespace, key, data, expires_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(namespace, key) DO UPDATE SET data=excluded.data, expires_at=excluded.expires_at""",
            (namespace, key, _json(data), time.time() + ttl),
        )
        conn.commit()

    # ------------------------------------------------------------------
    # rename history
    # ------------------------------------------------------------------
    def create_batch(
        self, batch_id: str, *, dry_run: bool, summary: dict,
        created_at: float | None = None, status: str = "done",
    ) -> None:
        conn = self.connection()
        conn.execute(
            "INSERT INTO batches (id, created_at, dry_run, status, summary) VALUES (?, ?, ?, ?, ?)",
            (batch_id, created_at or time.time(), 1 if dry_run else 0, status, _json(summary)),
        )
        conn.commit()

    def add_operations(self, batch_id: str, ops: list[dict]) -> None:
        conn = self.connection()
        conn.executemany(
            """INSERT INTO operations
               (batch_id, seq, kind, source, target, status, error, size, created_dirs, backend)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(batch_id, seq) DO UPDATE SET
                 kind=excluded.kind, source=excluded.source, target=excluded.target,
                 status=excluded.status, error=excluded.error, size=excluded.size,
                 created_dirs=excluded.created_dirs, backend=excluded.backend""",
            [
                (
                    batch_id, int(op.get("seq", index)), op.get("kind", "file"), op.get("source", ""),
                    op.get("target", ""), op.get("result", op.get("status", "")),
                    op.get("reason", op.get("error", "")),
                    int(op.get("size") or 0), _json(op.get("created_dirs") or []),
                    op.get("backend", "local"),
                )
                for index, op in enumerate(ops)
            ],
        )
        conn.commit()

    def finish_batch(self, batch_id: str, *, status: str, summary: dict) -> None:
        conn = self.connection()
        conn.execute(
            "UPDATE batches SET status=?, summary=? WHERE id=?",
            (status, _json(summary), batch_id),
        )
        conn.commit()

    def running_batches(self) -> list[str]:
        rows = self.connection().execute(
            "SELECT id FROM batches WHERE status IN ('running', 'interrupted') ORDER BY created_at"
        ).fetchall()
        return [str(row["id"]) for row in rows]

    def list_batches(self, limit: int = 30) -> list[dict]:
        rows = self.connection().execute(
            "SELECT * FROM batches ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["summary"] = json.loads(item.get("summary") or "{}")
            except json.JSONDecodeError:
                item["summary"] = {}
            result.append(item)
        return result

    def get_batch(self, batch_id: str) -> dict | None:
        row = self.connection().execute(
            "SELECT * FROM batches WHERE id=?", (batch_id,)
        ).fetchone()
        if not row:
            return None
        batch = dict(row)
        try:
            batch["summary"] = json.loads(batch.get("summary") or "{}")
        except json.JSONDecodeError:
            batch["summary"] = {}
        ops = self.connection().execute(
            "SELECT * FROM operations WHERE batch_id=? ORDER BY seq", (batch_id,)
        ).fetchall()
        parsed_ops = []
        for row in ops:
            item = dict(row)
            try:
                item["created_dirs"] = json.loads(item.get("created_dirs") or "[]")
            except json.JSONDecodeError:
                item["created_dirs"] = []
            parsed_ops.append(item)
        batch["operations"] = parsed_ops
        return batch

    def mark_batch_undone(self, batch_id: str, status: str = "undone") -> None:
        conn = self.connection()
        conn.execute(
            "UPDATE batches SET status=?, undone_at=? WHERE id=?",
            (status, time.time(), batch_id),
        )
        conn.commit()

    def update_operation_status(self, op_id: int, status: str, error: str = "") -> None:
        conn = self.connection()
        conn.execute(
            "UPDATE operations SET status=?, error=? WHERE id=?", (status, error, op_id)
        )
        conn.commit()

    # ------------------------------------------------------------------
    def stats(self) -> dict:
        conn = self.connection()
        def scalar(sql: str) -> int:
            row = conn.execute(sql).fetchone()
            return int(row[0]) if row else 0

        return {
            "probe_cache": scalar("SELECT COUNT(*) FROM probe_cache"),
            "batches": scalar("SELECT COUNT(*) FROM batches"),
            "renamed_ops": scalar("SELECT COUNT(*) FROM operations WHERE status='renamed'"),
            "last_batch": float(
                conn.execute("SELECT MAX(created_at) FROM batches").fetchone()[0] or 0
            ),
        }
