"""Real-time event broadcasting abstraction for ATM."""

from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

EventListener = Callable[[str, dict[str, Any]], None]


class EventBus:
    """Dispatches ATM events to Flask-SocketIO and optional in-process listeners."""

    def __init__(self, socketio: Any = None) -> None:
        self._socketio = socketio
        self._listeners: list[EventListener] = []

    def bind_socketio(self, socketio: Any) -> None:
        self._socketio = socketio

    def add_listener(self, listener: EventListener) -> None:
        self._listeners.append(listener)

    def emit(self, event_name: str, payload: dict[str, Any]) -> None:
        """Broadcast an event to connected WebSocket clients and local listeners."""
        message = {"event": event_name, **payload}
        if self._socketio is not None:
            try:
                self._socketio.emit(event_name, message, namespace="/")
            except Exception as exc:  # pragma: no cover - defensive runtime guard
                logger.warning("Failed to broadcast event %s: %s", event_name, exc)

        for listener in self._listeners:
            try:
                listener(event_name, message)
            except Exception as exc:
                logger.warning("Event listener error for %s: %s", event_name, exc)
