"""Data models and constants for ATM."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

TASK_STATUSES = frozenset(
    {"scheduled", "running", "completed", "failed", "unknown", "cancelled"}
)
MONITORING_MODES = frozenset({"standard", "advanced"})
LOG_STREAMS = frozenset({"stdout", "stderr", "system"})


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format with Z suffix."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def compute_duration_seconds(
    started_at: str | None, finished_at: str | None
) -> float | None:
    """Compute elapsed execution duration in seconds, if timestamps are available."""
    if not started_at:
        return None
    try:
        start_dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        if finished_at:
            end_dt = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
        else:
            end_dt = datetime.now(timezone.utc)
        return max(0.0, round((end_dt - start_dt).total_seconds(), 2))
    except ValueError:
        return None


@dataclass(slots=True)
class Task:
    id: int | None
    at_job_id: str | None
    command: str
    scheduled_at: str | None
    started_at: str | None
    finished_at: str | None
    status: str
    exit_code: int | None
    monitoring_mode: str
    queue: str | None = None
    owner: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> "Task":
        return cls(
            id=row["id"],
            at_job_id=row["at_job_id"],
            command=row["command"],
            scheduled_at=row["scheduled_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            status=row["status"],
            exit_code=row["exit_code"],
            monitoring_mode=row["monitoring_mode"],
            queue=row["queue"],
            owner=row["owner"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def to_dict(self) -> dict[str, Any]:
        duration = compute_duration_seconds(
            self.started_at,
            self.finished_at if self.status != "running" else None,
        )
        return {
            "id": self.id,
            "at_job_id": self.at_job_id,
            "display_id": f"AT-{self.at_job_id}" if self.at_job_id else f"TASK-{self.id}",
            "command": self.command,
            "scheduled_at": self.scheduled_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_seconds": duration,
            "status": self.status,
            "exit_code": self.exit_code,
            "monitoring_mode": self.monitoring_mode,
            "queue": self.queue,
            "owner": self.owner,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(slots=True)
class TaskLog:
    id: int | None
    task_id: int
    timestamp: str
    stream: str
    message: str

    @classmethod
    def from_row(cls, row: Any) -> "TaskLog":
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            timestamp=row["timestamp"],
            stream=row["stream"],
            message=row["message"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "timestamp": self.timestamp,
            "stream": self.stream,
            "message": self.message,
        }
