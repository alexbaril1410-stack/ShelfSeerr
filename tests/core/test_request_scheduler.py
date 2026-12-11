"""Tests for independent request scheduler workers."""

import threading

import pytest

from shelfmark.core import request_scheduler as scheduler


class _Config:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None, user_id=None):
        return self.values.get(key, default)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(scheduler, "_ctx", {})
    monkeypatch.setattr(
        scheduler,
        "_state",
        {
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
            for name in scheduler._JOB_NAMES
        },
    )
    monkeypatch.setattr(
        scheduler,
        "_job_locks",
        {name: threading.Lock() for name in scheduler._JOB_NAMES},
    )
    monkeypatch.setattr(
        scheduler,
        "app_config",
        _Config(AUTO_DOWNLOAD_ENABLED=True, HARDCOVER_SYNC_ENABLED=True),
    )


def _configure_runtime():
    user_db, queue_release = object(), object()
    scheduler.configure(user_db, queue_release, None)
    return user_db, queue_release


@pytest.mark.parametrize(
    ("job", "values", "expected"),
    [
        ("rss", {"AUTO_DOWNLOAD_RSS_INTERVAL_MINUTES": 15}, 900),
        ("historical", {"AUTO_DOWNLOAD_SEARCH_INTERVAL_MINUTES": 360}, 21600),
        ("retry", {"AUTO_DOWNLOAD_RETRY_INTERVAL_MINUTES": 20}, 1200),
        (
            "hardcover",
            {"HARDCOVER_SYNC_INTERVAL": 6, "HARDCOVER_SYNC_INTERVAL_UNIT": "hours"},
            21600,
        ),
    ],
)
def test_each_job_has_its_own_interval(monkeypatch, job, values, expected):
    monkeypatch.setattr(scheduler, "app_config", _Config(**values))
    assert scheduler.interval_seconds(job) == expected


def test_rss_and_historical_workers_use_approved_requests_and_separate_modes(monkeypatch):
    user_db, queue_release = _configure_runtime()
    calls = []
    monkeypatch.setattr(
        "shelfmark.core.auto_download.auto_download_pending",
        lambda db, **kwargs: calls.append((db, kwargs)) or {"queued": 0},
    )
    assert scheduler.run_once("rss")["status"] == "success"
    assert scheduler.run_once("historical")["status"] == "success"
    assert [item[1]["search_mode"] for item in calls] == ["rss", "historical"]
    assert all(item[1]["request_statuses"] == ("approved",) for item in calls)
    assert all(item[1]["reopen_status"] == "approved" for item in calls)
    assert calls[0][1]["ignore_backoff"] is True
    assert calls[1][1]["ignore_backoff"] is False
    assert all(item[0] is user_db and item[1]["queue_release"] is queue_release for item in calls)


def test_hardcover_worker_only_imports_wishlist_as_requests(monkeypatch):
    user_db, _ = _configure_runtime()
    calls = []
    monkeypatch.setattr(
        "shelfmark.core.hardcover_sync.sync_wishlist",
        lambda db, **kwargs: calls.append((db, kwargs)) or {"added": 2},
    )
    assert scheduler.run_once("hardcover")["status"] == "success"
    assert calls == [(user_db, {"db_path": None})]


def test_retry_worker_is_independent_and_scoped_to_approved(monkeypatch):
    user_db, queue_release = _configure_runtime()
    calls = []
    monkeypatch.setattr(
        "shelfmark.core.auto_download.retry_stale_downloads",
        lambda db, **kwargs: calls.append(("stale", db, kwargs)) or {"queued": 1},
    )
    monkeypatch.setattr(
        "shelfmark.core.auto_download.retry_failed_downloads",
        lambda db, **kwargs: calls.append(("failed", db, kwargs)) or {"queued": 0},
    )
    monkeypatch.setattr(
        scheduler,
        "app_config",
        _Config(
            AUTO_DOWNLOAD_ENABLED=True,
            AUTO_DOWNLOAD_RETRY_INTERVAL_MINUTES=20,
            AUTO_DOWNLOAD_RETRY_DAYS=7,
            AUTO_DOWNLOAD_FAILURE_RETRY_MINUTES=20,
        ),
    )
    assert scheduler.run_once("retry")["status"] == "success"
    assert [item[0] for item in calls] == ["failed", "stale"]
    for _kind, db, kwargs in calls:
        assert db is user_db
        assert kwargs["queue_release"] is queue_release
        assert kwargs["request_statuses"] == ("approved",)
        assert kwargs["reopen_status"] == "approved"
        assert kwargs["search_mode"] == "historical"


def test_one_jobs_lock_does_not_block_another_job(monkeypatch):
    _configure_runtime()
    calls = []
    monkeypatch.setattr(
        "shelfmark.core.auto_download.auto_download_pending",
        lambda db, **kwargs: calls.append(kwargs) or {"queued": 0},
    )
    scheduler._job_locks["rss"].acquire()
    try:
        assert scheduler.run_once("rss") == {"status": "busy", "job": "rss"}
        assert scheduler.run_once("historical")["status"] == "success"
    finally:
        scheduler._job_locks["rss"].release()
    assert len(calls) == 1
    assert calls[0]["search_mode"] == "historical"


def test_status_is_tracked_per_job():
    _configure_runtime()
    scheduler._state["rss"].update(
        status="success",
        last_started_at="2026-12-11T10:00:00+00:00",
        last_finished_at="2026-12-11T10:00:02+00:00",
        last_result={"queued": 1},
    )
    status = scheduler.get_status()
    assert status["rss"]["status"] == "success"
    assert status["rss"]["last_result"] == {"queued": 1}
    assert status["historical"]["status"] == "idle"


def test_job_exception_is_recorded_without_poisoning_other_jobs(monkeypatch):
    _configure_runtime()

    def fail(*_args, **_kwargs):
        raise RuntimeError("RSS provider unavailable")

    monkeypatch.setattr("shelfmark.core.auto_download.auto_download_pending", fail)
    monkeypatch.setattr(
        "shelfmark.core.hardcover_sync.sync_wishlist", lambda *_args, **_kwargs: {"added": 0}
    )
    assert scheduler.run_once("rss")["status"] == "error"
    assert scheduler.get_status()["rss"]["last_error"] == "RSS provider unavailable"
    assert scheduler.run_once("hardcover")["status"] == "success"


def test_execution_state_survives_a_scheduler_restart(tmp_path):
    database = str(tmp_path / "users.db")
    scheduler.configure(object(), object(), database)
    scheduler._state["rss"].update(
        status="success",
        last_started_at="2026-12-11T10:00:00+00:00",
        last_finished_at="2026-12-11T10:00:02+00:00",
        last_result={"queued": 2},
    )
    scheduler._persist_state("rss")
    scheduler._state["rss"].update(status="idle", last_result=None)

    scheduler._restore_persisted_state()

    assert scheduler._state["rss"]["status"] == "success"
    assert scheduler._state["rss"]["last_result"] == {"queued": 2}
