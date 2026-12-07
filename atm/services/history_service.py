"""History query and filtering service for executed ATM tasks."""

from __future__ import annotations

from typing import Any

from atm.database.db import Database
from atm.database.models import MONITORING_MODES, TASK_STATUSES, Task
from atm.services.task_service import ValidationError

HISTORY_DEFAULT_STATUSES = ("completed", "failed", "unknown", "cancelled")


class HistoryService:
    """Provides search and filtering over executed task history."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def list_history(
        self,
        *,
        search: str | None = None,
        status: str | None = None,
        mode: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []

        if status:
            if status not in TASK_STATUSES:
                raise ValidationError(f"Invalid status filter: {status}")
            clauses.append("status = ?")
            params.append(status)
        else:
            placeholders = ", ".join("?" for _ in HISTORY_DEFAULT_STATUSES)
            clauses.append(f"status IN ({placeholders})")
            params.extend(HISTORY_DEFAULT_STATUSES)

        if mode:
            if mode not in MONITORING_MODES:
                raise ValidationError(f"Invalid monitoring_mode filter: {mode}")
            clauses.append("monitoring_mode = ?")
            params.append(mode)

        if search:
            term = search.strip()
            if term:
                # Allow searching by numeric id, AT-<id>, TASK-<id>, or command substring
                normalized_num = term.upper().removeprefix("AT-").removeprefix("TASK-")
                like_term = f"%{term}%"
                if normalized_num.isdigit():
                    clauses.append(
                        "(id = ? OR at_job_id = ? OR command LIKE ?)"
                    )
                    params.extend([int(normalized_num), normalized_num, like_term])
                else:
                    clauses.append("(at_job_id LIKE ? OR command LIKE ?)")
                    params.extend([like_term, like_term])

        if date_from:
            clauses.append("COALESCE(finished_at, started_at, scheduled_at, created_at) >= ?")
            params.append(date_from.strip())

        if date_to:
            # If date-only (YYYY-MM-DD), include the full day
            end_val = date_to.strip()
            if len(end_val) == 10:
                end_val = end_val + "T23:59:59Z"
            clauses.append("COALESCE(finished_at, started_at, scheduled_at, created_at) <= ?")
            params.append(end_val)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))

        with self.db.connection() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM tasks {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = conn.execute(
                f"""
                SELECT * FROM tasks
                {where_sql}
                ORDER BY COALESCE(finished_at, started_at, scheduled_at, updated_at) DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, safe_limit, safe_offset],
            ).fetchall()

        return {
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": [Task.from_row(row).to_dict() for row in rows],
        }
