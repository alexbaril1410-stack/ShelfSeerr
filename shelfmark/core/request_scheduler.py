"""Independent automation cycles for RSS, historical search, retries and Hardcover."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from shelfmark.core.config import config as app_config
from shelfmark.core.logger import setup_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from shelfmark.core.user_db import UserDB

logger = setup_logger(__name__)
_JOB_NAMES = ("rss", "historical", "retry", "hardcover")
_WARMUP_SECONDS = 60
_MIN_INTERVAL_SECONDS = 60
_FALLBACK_INTERVAL_SECONDS = 300
_ctx_lock = threading.Lock()
_ctx: dict[str, Any] = {}
_thread_lock = threading.Lock()
_threads: dict[str, threading.Thread] = {}
_job_locks = {name: threading.Lock() for name in _JOB_NAMES}
_state_lock = threading.Lock()
_state: dict[str, dict[str, Any]] = {
    name: {
        "name": name,
        "status": "idle",
        "last_started_at": None,
        "last_finished_at": None,
        "next_run_at": None,
        "last_result": None,
        "last_error": None,
        "duration_seconds": None,
    }
    for name in _JOB_NAMES
}
_wake_events = {name: threading.Event() for name in _JOB_NAMES}


def configure(
    user_db: UserDB,
    queue_release: Callable[..., tuple[bool, str | None]],
    db_path: str | None,
) -> None:
    """Store shared runtime dependencies; worker execution remains isolated."""
    with _ctx_lock:
        _ctx.update(user_db=user_db, queue_release=queue_release, db_path=db_path)


def _number(value: object, default: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except TypeError, ValueError:
        return default


def interval_seconds(job: str) -> float:
    """Return one job's own configured interval."""
    if job == "rss":
        return max(
            _number(app_config.get("AUTO_DOWNLOAD_RSS_INTERVAL_MINUTES", 15), 15) * 60,
            _MIN_INTERVAL_SECONDS,
        )
    if job == "historical":
        return max(
            _number(app_config.get("AUTO_DOWNLOAD_SEARCH_INTERVAL_MINUTES", 360), 360) * 60,
            _MIN_INTERVAL_SECONDS,
        )
    if job == "retry":
        minutes = _number(app_config.get("AUTO_DOWNLOAD_FAILURE_RETRY_MINUTES", 0), 0)
        return max(minutes * 60, _MIN_INTERVAL_SECONDS) if minutes > 0 else 0
    if job == "hardcover":
        value = _number(app_config.get("HARDCOVER_SYNC_INTERVAL", 6), 6)
        unit = (
            str(app_config.get("HARDCOVER_SYNC_INTERVAL_UNIT", "hours") or "hours")
            .strip()
            .lower()
        )
        return max(value * (60 if unit == "minutes" else 3600), _MIN_INTERVAL_SECONDS)
    raise ValueError(f"Unknown scheduler job: {job}")


def is_enabled(job: str) -> bool:
    if job in {"rss", "historical"}:
        return bool(app_config.get("AUTO_DOWNLOAD_ENABLED", False))
    if job == "retry":
        return bool(app_config.get("AUTO_DOWNLOAD_ENABLED", False)) and interval_seconds(job) > 0
    if job == "hardcover":
        return bool(app_config.get("HARDCOVER_SYNC_ENABLED", False))
    raise ValueError(f"Unknown scheduler job: {job}")


def _runtime_context() -> tuple[
    UserDB | None, Callable[..., tuple[bool, str | None]] | None, str | None
]:
    with _ctx_lock:
        return _ctx.get("user_db"), _ctx.get("queue_release"), _ctx.get("db_path")


def _execute(job: str) -> Any:
    user_db, queue_release, db_path = _runtime_context()
    if user_db is None or (job != "hardcover" and queue_release is None):
        return {"status": "unconfigured"}
    if job == "hardcover":
        from shelfmark.core.hardcover_sync import sync_wishlist

        return sync_wishlist(user_db, db_path=db_path)
    if job == "retry":
        from shelfmark.core.auto_download import retry_failed_downloads

        return retry_failed_downloads(
            user_db,
            queue_release=queue_release,
            db_path=db_path,
            request_statuses=("approved",),
            reopen_status="approved",
            search_mode="historical",
        )
    from shelfmark.core.auto_download import auto_download_pending

    return auto_download_pending(
        user_db,
        queue_release=queue_release,
        db_path=db_path,
        ignore_backoff=(job == "rss"),
        request_statuses=("approved",),
        reopen_status="approved",
        search_mode=job,
    )


def run_once(job: str, *, force: bool = False) -> dict[str, Any]:
    """Run one worker; another worker can run at the same time."""
    if job not in _JOB_NAMES:
        raise ValueError(f"Unknown scheduler job: {job}")
    lock = _job_locks[job]
    if not lock.acquire(blocking=False):
        return {"status": "busy", "job": job}
    started = datetime.now(UTC)
    monotonic_start = time.monotonic()
    with _state_lock:
        _state[job].update(
            status="running",
            last_started_at=started.isoformat(),
            last_error=None,
            next_run_at=None,
        )
    try:
        if not force and not is_enabled(job):
            result, status = {"status": "disabled"}, "disabled"
        else:
            result = _execute(job)
            status = "success"
            if isinstance(result, dict) and result.get("status") in {"error", "unconfigured"}:
                status = str(result["status"])
    except Exception as exc:
        finished = datetime.now(UTC)
        interval = interval_seconds(job)
        logger.exception("Scheduler cycle %s failed", job)
        with _state_lock:
            _state[job].update(
                status="error",
                last_finished_at=finished.isoformat(),
                next_run_at=(finished + timedelta(seconds=interval)).isoformat()
                if interval
                else None,
                last_error=str(exc),
                duration_seconds=max(0.0, time.monotonic() - monotonic_start),
            )
        return {"status": "error", "job": job, "error": str(exc)}
    else:
        finished = datetime.now(UTC)
        interval = interval_seconds(job)
        with _state_lock:
            _state[job].update(
                status=status,
                last_finished_at=finished.isoformat(),
                next_run_at=(finished + timedelta(seconds=interval)).isoformat()
                if interval
                else None,
                last_result=result,
                last_error=None,
                duration_seconds=max(0.0, time.monotonic() - monotonic_start),
            )
        return {"status": status, "job": job, "result": result}
    finally:
        lock.release()


def trigger_async(job: str, *, force: bool = True) -> bool:
    """Manually start one worker without blocking the other three."""
    if job not in _JOB_NAMES or _job_locks[job].locked():
        return False
    threading.Thread(
        target=lambda: run_once(job, force=force),
        daemon=True,
        name=f"ShelfSeerrScheduler-{job}-manual",
    ).start()
    return True


def get_status() -> dict[str, dict[str, Any]]:
    """Expose the latest execution record and effective cadence for every worker."""
    with _state_lock:
        result = {name: dict(_state[name]) for name in _JOB_NAMES}
    for name, row in result.items():
        row["enabled"] = is_enabled(name)
        row["interval_seconds"] = interval_seconds(name)
    return result


def _job_loop(job: str) -> None:
    logger.info("Scheduler worker %s started", job)
    _wake_events[job].wait(_WARMUP_SECONDS)
    while True:
        try:
            if is_enabled(job):
                logger.info("Scheduler %s: %s", job, run_once(job))
        except Exception:
            logger.exception("Scheduler worker %s failed", job)
        try:
            interval = interval_seconds(job) or _FALLBACK_INTERVAL_SECONDS
        except Exception:
            logger.exception("Scheduler %s interval invalid; retrying shortly", job)
            interval = _FALLBACK_INTERVAL_SECONDS
        _wake_events[job].wait(interval)
        _wake_events[job].clear()


def start(
    user_db: UserDB,
    queue_release: Callable[..., tuple[bool, str | None]],
    db_path: str | None,
) -> None:
    """Start four idempotent, independently scheduled daemon workers."""
    configure(user_db, queue_release, db_path)
    with _thread_lock:
        for job in _JOB_NAMES:
            thread = _threads.get(job)
            if thread is not None and thread.is_alive():
                continue
            thread = threading.Thread(
                target=_job_loop,
                args=(job,),
                daemon=True,
                name=f"ShelfSeerrScheduler-{job}",
            )
            _threads[job] = thread
            thread.start()
    logger.info("Started independent scheduler workers: %s", ", ".join(_JOB_NAMES))
