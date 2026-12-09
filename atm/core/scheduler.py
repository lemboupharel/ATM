"""Background polling scheduler for AT queue synchronization."""

from __future__ import annotations

import logging
import threading
from typing import Any

from atm.core.collector import ATCollector
from atm.core.events import EventBus
from atm.database.models import utc_now_iso
from atm.services.task_service import TaskService

logger = logging.getLogger(__name__)


class ATScheduler:
    """Periodically polls `atq` and `atd` status and reconciles with SQLite."""

    def __init__(
        self,
        collector: ATCollector,
        task_service: TaskService,
        event_bus: EventBus,
        poll_interval: float = 2.0,
    ) -> None:
        self.collector = collector
        self.task_service = task_service
        self.event_bus = event_bus
        self.poll_interval = max(1.0, float(poll_interval))

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._last_sync_at: str | None = None
        self._last_error: str | None = None
        self._atd_status: dict[str, Any] = {
            "running": False,
            "status": "unknown",
            "atq_available": False,
            "details": "Not checked yet",
        }

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get_system_status(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "agent": {
                    "running": self.is_running,
                    "status": "running" if self.is_running else "stopped",
                    "poll_interval_seconds": self.poll_interval,
                    "last_sync_at": self._last_sync_at,
                    "last_error": self._last_error,
                },
                "atd": dict(self._atd_status),
                "server_time": utc_now_iso(),
            }

    def sync_once(self) -> dict[str, Any]:
        """Run a single collection + reconciliation pass."""
        try:
            atd_status = self.collector.check_atd_status()
            jobs = self.collector.collect_jobs()
            summary = self.task_service.sync_from_atq(
                jobs,
                atd_running=bool(atd_status.get("running")),
                collector=self.collector,
            )
            now = utc_now_iso()
            with self._state_lock:
                self._atd_status = atd_status
                self._last_sync_at = now
                self._last_error = None
            status_payload = self.get_system_status()
            self.event_bus.emit("system_status", status_payload)
            return summary
        except Exception as exc:
            logger.exception("Error during AT queue sync")
            with self._state_lock:
                self._last_error = str(exc)
            return {"error": str(exc)}

    def _run_loop(self) -> None:
        logger.info("ATM scheduler started (interval=%.1fs)", self.poll_interval)
        while not self._stop_event.is_set():
            self.sync_once()
            self._stop_event.wait(self.poll_interval)
        logger.info("ATM scheduler stopped")

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="atm-atq-scheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
