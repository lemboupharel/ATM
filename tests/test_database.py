"""Unit tests for SQLite persistence and log limits."""

from pathlib import Path

from atm.core.events import EventBus
from atm.database.db import Database
from atm.services.task_service import TaskService


def test_database_persists_across_reopen(tmp_path: Path):
    db_file = str(tmp_path / "atm_test.db")
    db1 = Database(db_file)
    svc1 = TaskService(db1, EventBus())

    res = svc1.handle_agent_event(
        {
            "event": "task_started",
            "command": "Nightly backup",
            "timestamp": "2026-12-07T20:00:00Z",
        }
    )
    task_id = res["task_id"]
    svc1.handle_agent_event(
        {
            "event": "task_output",
            "task_id": task_id,
            "stream": "stdout",
            "message": "Archive created.",
        }
    )
    svc1.handle_agent_event(
        {
            "event": "task_completed",
            "task_id": task_id,
            "exit_code": 0,
        }
    )
    db1.close()

    # Re-open from disk to verify persistence after restart
    db2 = Database(db_file)
    svc2 = TaskService(db2, EventBus())
    task = svc2.get_task_with_logs(task_id)
    assert task is not None
    assert task["status"] == "completed"
    assert task["exit_code"] == 0
    assert any(log["message"] == "Archive created." for log in task["logs"])
    db2.close()


def test_log_truncation_and_line_cap():
    db = Database(":memory:")
    svc = TaskService(
        db,
        EventBus(),
        max_log_line_bytes=40,
        max_logs_per_task=4,
    )
    res = svc.handle_agent_event({"event": "task_started", "command": "noisy.sh"})
    task_id = res["task_id"]

    # Already has 1 system log from task_started
    long_line = "x" * 200
    entry = svc.append_log(task_id, "stdout", long_line)
    assert entry is not None
    assert entry["message"].endswith("... [truncated]")

    svc.append_log(task_id, "stdout", "line 2")
    cap_notice = svc.append_log(task_id, "stdout", "line 3")
    assert cap_notice is not None
    assert cap_notice["stream"] == "system"
    assert "Log limit reached" in cap_notice["message"]

    # Further lines are dropped silently
    assert svc.append_log(task_id, "stdout", "line 4") is None
    db.close()
