"""Tiny in-process job runner with progress and cancellation."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .db import Database

log = logging.getLogger(__name__)


class JobCancelled(RuntimeError):
    pass


class VersionedDict(dict):
    def __init__(self, *args, **kwargs) -> None:
        self.revision = 0
        self.versions: dict[str, int] = {}
        # 扫描线程 / queue worker / on_group_done 写入，/partial 端点遍历读取，
        # 跨线程无外部锁：内部加锁避免遍历期间 resize 崩溃。
        self._lock = threading.RLock()
        super().__init__(*args, **kwargs)

    def __setitem__(self, key, value) -> None:
        with self._lock:
            self.revision += 1
            self.versions[str(key)] = self.revision
            super().__setitem__(key, value)

    def update(self, *args, **kwargs) -> None:
        values = dict(*args, **kwargs)
        for key, value in values.items():
            self[key] = value

    def changes_since(self, revision: int = 0) -> dict:
        with self._lock:
            if revision <= 0:
                return dict(self)
            return {
                key: value for key, value in list(self.items())
                if self.versions.get(str(key), 0) > revision
            }


@dataclass
class Job:
    id: str
    kind: str
    status: str = "queued"
    total: int = 0
    done: int = 0
    message: str = ""
    result: Any = None
    error: str = ""
    logs: list[str] = field(default_factory=list)
    partial: list[dict] = field(default_factory=list)
    discovered: int = 0
    meta: dict = field(default_factory=dict)
    manual_queue: list = field(default_factory=list)
    # 扫描收尾后 queue worker 即将退出，此后不再接受入队：
    # 否则条目无人消费，文件永久卡「已确认待整理」。
    queue_closed: bool = False
    # 已被整理成功移走的源路径：扫描线程的 on_group_done 用它把已手动
    # 整理过的文件从整组闸门剔除；/api/groups/apply 成功后同步写入。
    processed_paths: set = field(default_factory=set)
    paused: bool = False
    alert: str = ""
    pause_event: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self):
        self.pause_event.set()
    auto_states: dict = field(default_factory=VersionedDict)
    item_states: dict = field(default_factory=VersionedDict)
    item_issues: dict = field(default_factory=VersionedDict)
    scan_stage: str = ""
    current_file: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    queue_position: int = 0
    cancel_event: threading.Event = field(default_factory=threading.Event)
    _last_persist: float = 0.0

    def public(self, include_result: bool = False) -> dict:
        elapsed = max(0.0, time.time() - self.started_at) if self.started_at else 0.0
        rate = self.done / elapsed if elapsed > 0 and self.done > 0 else 0.0
        eta = max(0, int((self.total - self.done) / rate)) if rate and self.total > self.done else None
        phase_counts: dict[str, int] = {}
        for value in self.auto_states.values():
            status = str((value or {}).get("status") or "unknown")
            phase_counts[status] = phase_counts.get(status, 0) + 1
        data = {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "total": self.total,
            "done": self.done,
            "message": self.message,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "cancelable": self.status in ("queued", "running"),
            "logs": self.logs[-80:],
            "discovered": self.discovered,
            "meta": self.meta,
            "paused": self.paused,
            "alert": self.alert,
            "current_file": self.current_file,
            "scan_stage": self.scan_stage,
            "started_at": self.started_at or None,
            "eta_seconds": eta,
            "queue_position": self.queue_position,
            "phase_counts": phase_counts,
        }
        if include_result and self.status in ("done", "cancelled", "error"):
            data["result"] = self.result
        return data


class JobManager:
    def __init__(self, db: Database, max_workers: int = 2, terminal_ttl: float = 900) -> None:
        self.db = db
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self.jobs: dict[str, Job] = {}
        self.lock = threading.RLock()
        self.terminal_ttl = float(terminal_ttl)
        self.waiting: dict[str, tuple[Callable, int | None]] = {}
        self.scheduled: set[str] = set()
        self.stopping = False

    def _evict_terminal_locked(self) -> None:
        cutoff = time.time() - self.terminal_ttl
        expired = [
            job_id for job_id, job in self.jobs.items()
            if job.status in ("done", "cancelled", "error") and job.updated_at < cutoff
        ]
        for job_id in expired:
            self.jobs.pop(job_id, None)

    def submit(
        self,
        kind: str,
        fn: Callable[[Callable, threading.Event], Any],
        *,
        limit: int | None = None,
        queue: bool = False,
    ) -> Job | None:
        job = Job(id=uuid.uuid4().hex, kind=kind)
        with self.lock:
            if self.stopping:
                raise RuntimeError("任务管理器正在停止")
            active = sum(
                1 for item in self.jobs.values()
                if item.id in self.scheduled and item.kind == kind
                and item.status in ("queued", "running")
            )
            if limit is not None and active >= limit and not queue:
                return None
            job.message = "等待空闲执行槽位" if limit is not None and active >= limit else "等待调度"
            self.jobs[job.id] = job
            self.waiting[job.id] = (fn, limit)
        self.db.upsert_job(
            job.id, kind=kind, status="queued", message=job.message,
            created_at=job.created_at, updated_at=job.updated_at,
        )
        with self.lock:
            self._schedule_locked(kind)
        return job

    def _schedule_locked(self, kind: str) -> None:
        if self.stopping:
            return
        for job_id, (fn, limit) in list(self.waiting.items()):
            job = self.jobs.get(job_id)
            if job is None or job.kind != kind:
                continue
            active = sum(
                1 for item in self.jobs.values()
                if item.id in self.scheduled and item.kind == kind
                and item.status in ("queued", "running")
            )
            if limit is not None and active >= limit:
                continue
            self.waiting.pop(job_id, None)
            self.scheduled.add(job_id)
            job.message = "等待执行"
            self.executor.submit(self._run, job, fn)
        waiting_ids = [
            job_id for job_id, job in self.jobs.items() if job_id in self.waiting
        ]
        waiting_ids.sort(key=lambda job_id: self.jobs[job_id].created_at)
        for position, job_id in enumerate(waiting_ids, 1):
            self.jobs[job_id].queue_position = position

    def _persist(self, job: Job, *, force: bool = False, with_result: bool = False) -> None:
        now = time.time()
        if not force and now - job._last_persist < 1.5:
            return
        job._last_persist = now
        self.db.upsert_job(
            job.id,
            kind=job.kind,
            status=job.status,
            total=job.total,
            done=job.done,
            message=job.message,
            error=job.error,
            result=job.result if with_result else None,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    def _run(self, job: Job, fn: Callable[[Callable, threading.Event], Any]) -> None:
        def add_log(message: str) -> None:
            text = str(message or "").strip()
            if not text:
                return
            with self.lock:
                if not job.logs or job.logs[-1] != text:
                    job.logs.append(f"{time.strftime('%H:%M:%S')} {text}")
                    job.logs[:] = job.logs[-200:]

        def progress(done: int, total: int, message: str = "") -> None:
            with self.lock:
                job.done = int(done)
                job.total = int(total)
                if message:
                    job.message = message
                job.updated_at = time.time()
            if message:
                add_log(message)
            self._persist(job)

        with self.lock:
            job.status = "running"
            job.message = "任务开始"
            job.started_at = time.time()
            job.updated_at = time.time()
        self._persist(job, force=True)
        try:
            if job.cancel_event.is_set():
                raise JobCancelled()
            result = fn(progress, job.cancel_event)
            add_log("任务完成")
            with self.lock:
                job.result = result
                job.status = "cancelled" if job.cancel_event.is_set() else "done"
                job.message = "已取消" if job.cancel_event.is_set() else "完成"
                if isinstance(result, dict) and isinstance(result.get("stats"), dict):
                    job.total = int(result["stats"].get("total") or job.total)
                    job.done = job.total
                job.updated_at = time.time()
            self._persist(job, force=True, with_result=True)
        except JobCancelled:
            add_log("任务已取消")
            with self.lock:
                job.status = "cancelled"
                job.message = "已取消"
                job.updated_at = time.time()
            self._persist(job, force=True, with_result=True)
        except Exception as exc:
            log.exception("job %s failed", job.id)
            add_log(f"任务失败：{exc}")
            with self.lock:
                job.status = "error"
                job.error = f"{type(exc).__name__}: {exc}"
                job.message = "失败"
                job.updated_at = time.time()
            self._persist(job, force=True, with_result=True)
        finally:
            with self.lock:
                self.scheduled.discard(job.id)
                self._schedule_locked(job.kind)

    def partial(self, job_id: str) -> list[dict] | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            return list(job.partial)

    def partial_page(self, job_id: str, since: int = 0, limit: int = 500) -> tuple[list[dict], int] | None:
        with self.lock:
            self._evict_terminal_locked()
            job = self.jobs.get(job_id)
            if job is None:
                return None
            total = len(job.partial)
            return job.partial[since:since + limit], total

    def get(self, job_id: str, include_result: bool = False) -> dict | None:
        with self.lock:
            self._evict_terminal_locked()
            job = self.jobs.get(job_id)
            if job is not None:
                return job.public(include_result=include_result)
        stored = self.db.get_job(job_id, include_result=include_result)
        if stored is None:
            return None
        return {
            "id": stored["id"],
            "kind": stored["kind"],
            "status": stored["status"],
            "total": stored["total"],
            "done": stored["done"],
            "message": stored["message"],
            "error": stored["error"],
            "created_at": stored["created_at"],
            "updated_at": stored["updated_at"],
            "cancelable": False,
            **({"result": stored["result"]} if include_result else {}),
        }

    def result(self, job_id: str) -> Any:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is not None:
                return job.result
        stored = self.db.get_job(job_id, include_result=True)
        return stored.get("result") if stored else None

    def pause(self, job_id: str, paused: bool) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in ("queued", "running"):
                return False
            job.paused = paused
            if paused:
                job.pause_event.clear()
                job.message = "已暂停"
            else:
                job.pause_event.set()
                job.message = "继续运行"
            job.updated_at = time.time()
        return True

    def cancel(self, job_id: str) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in ("queued", "running"):
                return False
            job.cancel_event.set()
            job.pause_event.set()
            if job_id in self.waiting:
                self.waiting.pop(job_id, None)
                job.status = "cancelled"
                job.message = "已取消"
                job.updated_at = time.time()
                self._persist(job, force=True)
                self._schedule_locked(job.kind)
            else:
                job.message = "正在取消…"
        return True

    def pause_all(self, paused: bool) -> int:
        with self.lock:
            ids = [
                job.id for job in self.jobs.values()
                if job.status in ("queued", "running")
            ]
        changed = sum(1 for job_id in ids if self.pause(job_id, paused))
        return changed

    def shutdown(self, wait: bool = True) -> None:
        with self.lock:
            self.stopping = True
            active = [
                job for job in self.jobs.values()
                if job.status in ("queued", "running")
            ]
            for job in active:
                job.cancel_event.set()
                job.pause_event.set()
                job.message = "服务停止，正在取消…"
            waiting = list(self.waiting)
            self.waiting.clear()
        for job_id in waiting:
            job = self.jobs.get(job_id)
            if job is not None:
                job.status = "cancelled"
                job.message = "服务停止，等待任务已取消"
                job.updated_at = time.time()
                self._persist(job, force=True)
        self.executor.shutdown(wait=wait, cancel_futures=False)

    def clear_scan_root(self, root: str, *, keep_active: bool = True) -> int:
        """Drop terminal scan jobs for *root* from memory and SQLite."""
        with self.lock:
            stale = [
                job.id for job in self.jobs.values()
                if job.kind == "scan"
                and (job.meta or {}).get("root") == root
                and not (keep_active and job.status in ("queued", "running"))
            ]
            for job_id in stale:
                self.jobs.pop(job_id, None)
        return self.db.delete_scan_jobs(root, keep_active=keep_active)

    def list(self, limit: int = 20) -> list[dict]:
        with self.lock:
            self._evict_terminal_locked()
            live = [job.public() for job in self.jobs.values()]
        if not live:
            return self.db.list_jobs(limit)
        live_ids = {item["id"] for item in live}
        stored = self.db.list_jobs(limit)
        merged = live + [item for item in stored if item["id"] not in live_ids]
        merged.sort(key=lambda item: item.get("created_at", 0), reverse=True)
        return merged[:limit]


def group_override(items: list[dict]) -> dict:
    """Fields a group-level manual edit applies to every episode."""
    first = items[0] if items else {}
    override: dict = {"manual": dict(first.get("manual") or {})}
    for key in ("tmdb_id", "media_type", "title", "year"):
        value = first.get(key)
        if value not in (None, ""):
            override[key] = value
    return override


def apply_group_override(request: dict, override: dict | None) -> dict:
    """Merge a group override into one per-file plan request."""
    if not override:
        return request
    manual = {**(request.get("manual") or {}), **(override.get("manual") or {})}
    if manual:
        request["manual"] = manual
    for key in ("tmdb_id", "media_type", "title", "year"):
        value = override.get(key)
        if value not in (None, ""):
            request[key] = value
    return request


def collect_group_requests(
    group_items: list, override: dict | None = None, mode: str = "inplace"
) -> list[dict]:
    """Build plan requests for one finished group (one show / movie dir).

    Every file participates, including files whose TMDB match failed: a bare
    request without tmdb_id makes build_plan mark the group incomplete, so
    nothing is organized until the whole show is recognized and every file
    has its required fields.
    """
    requests: list[dict] = []
    for item in group_items:
        if isinstance(item, dict):
            requests.append(apply_group_override(dict(item), override))
            continue
        match = item.match
        release = item.release
        request = {
            "path": item.path,
            "mode": mode,
            "tmdb_id": match.tmdb_id if match else None,
            "media_type": match.media_type if match else None,
            "season": release.season if release else None,
            "episode": release.episode if release else None,
        }
        requests.append(apply_group_override(request, override))
    return requests


def _apply_undone_to_result(result: dict, source_set: set[str]) -> bool:
    """Flip one scan-job result after an undo: restored files must no longer
    appear organized. Returns True when anything changed."""
    touched = False
    touched_groups: set[str] = set()
    for item in result.get("items") or []:
        path = str(item.get("path") or "")
        if path and os.path.normpath(path) in source_set and item.get("organized"):
            item["organized"] = False
            touched = True
            touched_groups.add(os.path.dirname(path))
    item_states = result.get("item_states")
    if isinstance(item_states, dict):
        for path, state in list(item_states.items()):
            if path and os.path.normpath(path) in source_set and state in ("done", "skipped"):
                item_states[path] = "recognized"
                touched = True
    auto_states = result.get("auto_states")
    if isinstance(auto_states, dict):
        for key, value in auto_states.items():
            if key in touched_groups and isinstance(value, dict) and value.get("status") in ("done", "skipped"):
                value["status"] = "recognized"
                touched = True
    return touched


def mark_sources_undone(self, sources: set[str]) -> int:
    """P0#1: after an undo, rewrite scan-job results (live + persisted rows,
    covering jobs restored from the DB after a restart) so restored files no
    longer show as organized on refresh."""
    source_set = {os.path.normpath(str(s)) for s in sources if s}
    if not source_set:
        return 0
    candidates: dict[str, dict] = {}
    with self.lock:
        for job in self.jobs.values():
            if job.kind == "scan" and job.status == "done" and isinstance(job.result, dict):
                candidates[job.id] = job.result
    for job_id, result in self.db.scan_job_results():
        candidates.setdefault(job_id, result)
    changed = 0
    for job_id, result in candidates.items():
        if not _apply_undone_to_result(result, source_set):
            continue
        changed += 1
        self.db.save_job_result(job_id, result)
        with self.lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job.result = result
    return changed


JobManager.mark_sources_undone = mark_sources_undone
