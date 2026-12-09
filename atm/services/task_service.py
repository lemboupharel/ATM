"""Task lifecycle, AT queue reconciliation, and agent event processing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from atm.core.collector import ATJob
from atm.core.events import EventBus
from atm.database.db import Database
from atm.database.models import (
    LOG_STREAMS,
    MONITORING_MODES,
    TASK_STATUSES,
    Task,
    TaskLog,
    utc_now_iso,
)


class ValidationError(ValueError):
    """Raised when an incoming API or agent event payload is invalid."""


class TaskService:
    """Manages task persistence, AT queue sync, and real-time event emission."""

    def __init__(
        self,
        db: Database,
        event_bus: EventBus,
        *,
        max_log_line_bytes: int = 4096,
        max_logs_per_task: int = 2000,
    ) -> None:
        self.db = db
        self.event_bus = event_bus
        self.max_log_line_bytes = max_log_line_bytes
        self.max_logs_per_task = max_logs_per_task

    def list_tasks(
        self,
        *,
        status: str | None = None,
        mode: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if status:
            if status not in TASK_STATUSES:
                raise ValidationError(f"Invalid status filter: {status}")
            clauses.append("status = ?")
            params.append(status)

        if mode:
            if mode not in MONITORING_MODES:
                raise ValidationError(f"Invalid monitoring_mode filter: {mode}")
            clauses.append("monitoring_mode = ?")
            params.append(mode)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 500))
        params.append(safe_limit)

        query = f"""
            SELECT * FROM tasks
            {where_sql}
            ORDER BY
                CASE status
                    WHEN 'running' THEN 0
                    WHEN 'scheduled' THEN 1
                    ELSE 2
                END,
                COALESCE(started_at, scheduled_at, updated_at) DESC,
                id DESC
            LIMIT ?
        """
        with self.db.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [Task.from_row(row).to_dict() for row in rows]

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        return Task.from_row(row).to_dict()

    def get_task_logs(self, task_id: int, limit: int = 500) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), self.max_logs_per_task))
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM task_logs
                WHERE task_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (task_id, safe_limit),
            ).fetchall()
        return [TaskLog.from_row(row).to_dict() for row in rows]

    def get_task_with_logs(
        self, task_id: int, log_limit: int = 500
    ) -> dict[str, Any] | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        task["logs"] = self.get_task_logs(task_id, limit=log_limit)
        return task

    def get_stats(self) -> dict[str, int]:
        counts = {
            "scheduled": 0,
            "running": 0,
            "completed": 0,
            "failed": 0,
            "unknown": 0,
            "cancelled": 0,
            "total": 0,
        }
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status"
            ).fetchall()
        for row in rows:
            st = row["status"]
            cnt = int(row["cnt"])
            if st in counts:
                counts[st] = cnt
            counts["total"] += cnt
        return counts

    def _truncate_message(self, message: str) -> str:
        encoded = message.encode("utf-8", errors="replace")
        if len(encoded) <= self.max_log_line_bytes:
            return message
        suffix = " ... [truncated]"
        budget = max(16, self.max_log_line_bytes - len(suffix))
        clipped = encoded[:budget].decode("utf-8", errors="ignore")
        return clipped + suffix

    def append_log(
        self,
        task_id: int,
        stream: str,
        message: str,
        timestamp: str | None = None,
    ) -> dict[str, Any] | None:
        if stream not in LOG_STREAMS:
            raise ValidationError(f"Invalid log stream: {stream}")

        ts = timestamp or utc_now_iso()
        safe_message = self._truncate_message(str(message))

        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM task_logs WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            existing_count = int(row["cnt"]) if row else 0

            if existing_count >= self.max_logs_per_task:
                return None

            if existing_count == self.max_logs_per_task - 1:
                stream = "system"
                safe_message = (
                    f"Log limit reached ({self.max_logs_per_task} lines). "
                    "Further output will not be stored."
                )

            cur = conn.execute(
                """
                INSERT INTO task_logs (task_id, timestamp, stream, message)
                VALUES (?, ?, ?, ?)
                """,
                (task_id, ts, stream, safe_message),
            )
            log_id = cur.lastrowid

        return {
            "id": log_id,
            "task_id": task_id,
            "timestamp": ts,
            "stream": stream,
            "message": safe_message,
        }

    def sync_from_atq(
        self,
        at_jobs: list[ATJob],
        *,
        atd_running: bool = False,
        collector: Any = None,
    ) -> dict[str, int]:
        """Reconcile a fresh `atq` snapshot against the SQLite task table."""
        now = utc_now_iso()
        seen_ids: set[str] = set()
        events_to_emit: list[tuple[str, dict[str, Any]]] = []
        created_count = 0
        updated_count = 0
        disappeared_count = 0

        with self.db.connection() as conn:
            active_rows = conn.execute(
                """
                SELECT * FROM tasks
                WHERE at_job_id IS NOT NULL
                  AND status IN ('scheduled', 'running')
                """
            ).fetchall()
            active_by_at_id: dict[str, Task] = {
                row["at_job_id"]: Task.from_row(row) for row in active_rows
            }

            for job in at_jobs:
                seen_ids.add(job.at_job_id)
                existing = active_by_at_id.get(job.at_job_id)

                if existing is None:
                    status = "running" if job.is_running_in_at else "scheduled"
                    started_at = now if status == "running" else None
                    cur = conn.execute(
                        """
                        INSERT INTO tasks (
                            at_job_id, command, scheduled_at, started_at, finished_at,
                            status, exit_code, monitoring_mode, queue, owner,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?, ?, ?, ?)
                        """,
                        (
                            job.at_job_id,
                            job.command,
                            job.scheduled_at,
                            started_at,
                            status,
                            job.monitoring_mode,
                            job.queue,
                            job.owner,
                            now,
                            now,
                        ),
                    )
                    task_id = int(cur.lastrowid)
                    conn.execute(
                        """
                        INSERT INTO task_logs (task_id, timestamp, stream, message)
                        VALUES (?, ?, 'system', ?)
                        """,
                        (
                            task_id,
                            now,
                            f"Detected in AT queue (job #{job.at_job_id}, mode: {job.monitoring_mode}).",
                        ),
                    )
                    new_row = conn.execute(
                        "SELECT * FROM tasks WHERE id = ?", (task_id,)
                    ).fetchone()
                    task_dict = Task.from_row(new_row).to_dict()
                    event_name = (
                        "task_started" if status == "running" else "task_scheduled"
                    )
                    events_to_emit.append(
                        (
                            event_name,
                            {
                                "task_id": task_id,
                                "at_job_id": job.at_job_id,
                                "command": task_dict["command"],
                                "status": task_dict["status"],
                                "timestamp": now,
                                "task": task_dict,
                            },
                        )
                    )
                    created_count += 1
                else:
                    # Update existing active task if queue/status/command changed
                    new_status = existing.status
                    new_started_at = existing.started_at
                    changed = False

                    if job.is_running_in_at and existing.status == "scheduled":
                        new_status = "running"
                        new_started_at = now
                        changed = True

                    if job.command and job.command != existing.command and not job.command.startswith("AT job #"):
                        changed = True

                    if job.queue != existing.queue or job.scheduled_at != existing.scheduled_at:
                        changed = True

                    if changed:
                        new_command = (
                            job.command
                            if job.command and not job.command.startswith("AT job #")
                            else existing.command
                        )
                        conn.execute(
                            """
                            UPDATE tasks
                            SET command = ?, scheduled_at = ?, started_at = ?,
                                status = ?, queue = ?, owner = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                new_command,
                                job.scheduled_at,
                                new_started_at,
                                new_status,
                                job.queue,
                                job.owner,
                                now,
                                existing.id,
                            ),
                        )
                        upd_row = conn.execute(
                            "SELECT * FROM tasks WHERE id = ?", (existing.id,)
                        ).fetchone()
                        task_dict = Task.from_row(upd_row).to_dict()
                        ev = (
                            "task_started"
                            if new_status == "running" and existing.status == "scheduled"
                            else "task_updated"
                        )
                        events_to_emit.append(
                            (
                                ev,
                                {
                                    "task_id": existing.id,
                                    "at_job_id": existing.at_job_id,
                                    "command": task_dict["command"],
                                    "status": task_dict["status"],
                                    "timestamp": now,
                                    "task": task_dict,
                                },
                            )
                        )
                        updated_count += 1

            # Handle tasks that disappeared from `atq`
            now_dt = datetime.now(timezone.utc)
            for at_id, task in active_by_at_id.items():
                if at_id in seen_ids:
                    continue

                if task.monitoring_mode == "standard":
                    sched_dt = None
                    if task.scheduled_at:
                        try:
                            sched_dt = datetime.fromisoformat(
                                task.scheduled_at.replace("Z", "+00:00")
                            )
                        except ValueError:
                            sched_dt = None

                    # 1. Removed well before scheduled time -> cancelled (e.g. atrm)
                    if (
                        task.status == "scheduled"
                        and sched_dt is not None
                        and (sched_dt - now_dt) > timedelta(seconds=15)
                    ):
                        new_status = "cancelled"
                        emit_name = "task_updated"
                        started_val = task.started_at
                        log_msg = "Job removed from AT queue before its scheduled time (cancelled)."
                    # 2. Was running (`=`) OR reached scheduled time while `atd` is active -> executed
                    elif task.status == "running" or (
                        atd_running
                        and sched_dt is not None
                        and (sched_dt - now_dt) <= timedelta(seconds=15)
                    ):
                        journal_err = (
                            collector.check_atd_journal_errors(task.at_job_id)
                            if collector is not None and task.at_job_id
                            else None
                        )
                        mail_output = (
                            collector.read_at_job_mail_output(task.at_job_id, task.owner)
                            if collector is not None and task.at_job_id
                            else None
                        )
                        started_val = task.started_at or task.scheduled_at or now
                        if journal_err:
                            new_status = "failed"
                            emit_name = "task_failed"
                            log_msg = f"atd reported an execution error: {journal_err}"
                        else:
                            new_status = "completed"
                            emit_name = "task_completed"
                            log_msg = (
                                "Executed by atd (standard atq mode — Linux atd "
                                "does not report numeric exit codes)."
                            )

                        if mail_output:
                            for out_line in mail_output.splitlines()[:200]:
                                conn.execute(
                                    """
                                    INSERT INTO task_logs (task_id, timestamp, stream, message)
                                    VALUES (?, ?, 'stdout', ?)
                                    """,
                                    (task.id, now, self._truncate_message(out_line)),
                                )
                    # 3. Left queue while atd is inactive or schedule unknown -> unknown
                    else:
                        new_status = "unknown"
                        emit_name = "task_updated"
                        started_val = task.started_at
                        log_msg = (
                            "Task left the AT queue while atd was inactive; "
                            "execution outcome could not be verified."
                        )

                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = ?, started_at = ?, finished_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (new_status, started_val, now, now, task.id),
                    )
                    conn.execute(
                        """
                        INSERT INTO task_logs (task_id, timestamp, stream, message)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            task.id,
                            now,
                            "stderr" if new_status == "failed" else "system",
                            log_msg,
                        ),
                    )
                    upd_row = conn.execute(
                        "SELECT * FROM tasks WHERE id = ?", (task.id,)
                    ).fetchone()
                    task_dict = Task.from_row(upd_row).to_dict()
                    events_to_emit.append(
                        (
                            emit_name,
                            {
                                "task_id": task.id,
                                "at_job_id": task.at_job_id,
                                "command": task_dict["command"],
                                "status": new_status,
                                "timestamp": now,
                                "task": task_dict,
                            },
                        )
                    )
                    disappeared_count += 1
                elif task.monitoring_mode == "advanced" and task.status == "scheduled":
                    # Allow a grace window for the ATM runner to report task_started
                    grace_expired = False
                    if task.scheduled_at:
                        try:
                            sched_dt = datetime.fromisoformat(
                                task.scheduled_at.replace("Z", "+00:00")
                            )
                            if now_dt - sched_dt > timedelta(seconds=120):
                                grace_expired = True
                        except ValueError:
                            grace_expired = True
                    if grace_expired:
                        conn.execute(
                            """
                            UPDATE tasks
                            SET status = 'unknown', finished_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (now, now, task.id),
                        )
                        conn.execute(
                            """
                            INSERT INTO task_logs (task_id, timestamp, stream, message)
                            VALUES (?, ?, 'system', ?)
                            """,
                            (
                                task.id,
                                now,
                                "Tracked task left the AT queue without reporting execution to ATM.",
                            ),
                        )
                        upd_row = conn.execute(
                            "SELECT * FROM tasks WHERE id = ?", (task.id,)
                        ).fetchone()
                        task_dict = Task.from_row(upd_row).to_dict()
                        events_to_emit.append(
                            (
                                "task_updated",
                                {
                                    "task_id": task.id,
                                    "at_job_id": task.at_job_id,
                                    "command": task_dict["command"],
                                    "status": "unknown",
                                    "timestamp": now,
                                    "task": task_dict,
                                },
                            )
                        )
                        disappeared_count += 1

        # Emit after DB transaction commits
        for event_name, payload in events_to_emit:
            self.event_bus.emit(event_name, payload)

        return {
            "created": created_count,
            "updated": updated_count,
            "disappeared": disappeared_count,
        }

    def handle_agent_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate, persist, and broadcast an event from ATM Runner (Mode 2)."""
        if not isinstance(payload, dict):
            raise ValidationError("Payload must be a JSON object.")

        event = payload.get("event")
        if event not in {
            "task_started",
            "task_output",
            "task_completed",
            "task_failed",
            "task_cancelled",
        }:
            raise ValidationError(f"Unsupported agent event: {event!r}")

        ts = payload.get("timestamp") or utc_now_iso()
        now = utc_now_iso()

        if event == "task_started":
            command = str(payload.get("command") or "").strip()
            if not command:
                raise ValidationError("Field 'command' is required for task_started.")
            if len(command) > 1000:
                command = command[:1000]

            at_job_id = payload.get("at_job_id")
            if at_job_id is not None:
                at_job_id = str(at_job_id).strip() or None

            with self.db.connection() as conn:
                existing_row = None
                if at_job_id:
                    existing_row = conn.execute(
                        """
                        SELECT * FROM tasks
                        WHERE at_job_id = ? AND status IN ('scheduled', 'running')
                        ORDER BY id DESC LIMIT 1
                        """,
                        (at_job_id,),
                    ).fetchone()
                else:
                    # `atd` does not inject ATM_AT_JOB_ID; correlate automatically
                    # with the earliest scheduled/running advanced AT job matching `command`.
                    existing_row = conn.execute(
                        """
                        SELECT * FROM tasks
                        WHERE at_job_id IS NOT NULL
                          AND monitoring_mode = 'advanced'
                          AND status IN ('scheduled', 'running')
                          AND command = ?
                        ORDER BY scheduled_at ASC, id ASC LIMIT 1
                        """,
                        (command,),
                    ).fetchone()

                if existing_row is not None:
                    task_id = int(existing_row["id"])
                    conn.execute(
                        """
                        UPDATE tasks
                        SET command = ?, started_at = ?, status = 'running',
                            monitoring_mode = 'advanced', updated_at = ?
                        WHERE id = ?
                        """,
                        (command, ts, now, task_id),
                    )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO tasks (
                            at_job_id, command, scheduled_at, started_at, finished_at,
                            status, exit_code, monitoring_mode, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, NULL, 'running', NULL, 'advanced', ?, ?)
                        """,
                        (at_job_id, command, ts, ts, now, now),
                    )
                    task_id = int(cur.lastrowid)

                conn.execute(
                    """
                    INSERT INTO task_logs (task_id, timestamp, stream, message)
                    VALUES (?, ?, 'system', ?)
                    """,
                    (task_id, ts, "Execution started via ATM Runner."),
                )
                row = conn.execute(
                    "SELECT * FROM tasks WHERE id = ?", (task_id,)
                ).fetchone()
                task_dict = Task.from_row(row).to_dict()

            self.event_bus.emit(
                "task_started",
                {
                    "task_id": task_id,
                    "at_job_id": task_dict["at_job_id"],
                    "command": task_dict["command"],
                    "status": "running",
                    "timestamp": ts,
                    "task": task_dict,
                },
            )
            return {"status": "ok", "task_id": task_id, "task": task_dict}

        # All other events require an existing integer task_id
        raw_task_id = payload.get("task_id")
        try:
            task_id = int(raw_task_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Valid integer 'task_id' is required.") from exc

        existing_task = self.get_task(task_id)
        if existing_task is None:
            raise ValidationError(f"Task {task_id} not found.")

        if event == "task_output":
            stream = payload.get("stream", "stdout")
            if stream not in LOG_STREAMS:
                raise ValidationError(f"Invalid stream: {stream!r}")
            message = payload.get("message")
            if message is None:
                raise ValidationError("Field 'message' is required for task_output.")

            log_entry = self.append_log(task_id, stream, str(message), timestamp=ts)
            if log_entry is not None:
                self.event_bus.emit(
                    "task_output",
                    {
                        "task_id": task_id,
                        "stream": log_entry["stream"],
                        "message": log_entry["message"],
                        "timestamp": log_entry["timestamp"],
                        "log": log_entry,
                    },
                )
            return {"status": "ok", "task_id": task_id, "log": log_entry}

        # Terminal lifecycle events: task_completed / task_failed / task_cancelled
        exit_code = payload.get("exit_code")
        if exit_code is not None:
            try:
                exit_code = int(exit_code)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Field 'exit_code' must be an integer.") from exc

        status_map = {
            "task_completed": "completed",
            "task_failed": "failed",
            "task_cancelled": "cancelled",
        }
        new_status = status_map[event]
        if new_status == "completed" and exit_code is None:
            exit_code = 0

        summary_msg = (
            f"Execution {new_status} (exit code {exit_code})."
            if exit_code is not None
            else f"Execution {new_status}."
        )

        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, exit_code = ?, finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, exit_code, ts, now, task_id),
            )
            conn.execute(
                """
                INSERT INTO task_logs (task_id, timestamp, stream, message)
                VALUES (?, ?, 'system', ?)
                """,
                (task_id, ts, summary_msg),
            )
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            task_dict = Task.from_row(row).to_dict()

        emit_event = event if event in {"task_completed", "task_failed"} else "task_updated"
        self.event_bus.emit(
            emit_event,
            {
                "task_id": task_id,
                "at_job_id": task_dict["at_job_id"],
                "command": task_dict["command"],
                "status": new_status,
                "exit_code": exit_code,
                "timestamp": ts,
                "task": task_dict,
            },
        )
        return {"status": "ok", "task_id": task_id, "task": task_dict}
