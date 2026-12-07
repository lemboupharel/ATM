"""Flask + Flask-SocketIO application factory and entrypoint for ATM."""

from __future__ import annotations

import hmac
import logging
from typing import Any

from flask import Flask, Response, render_template, request
from flask_socketio import SocketIO

from atm.api.routes import create_api_blueprint
from atm.config import load_config_class
from atm.core.collector import ATCollector
from atm.core.events import EventBus
from atm.core.scheduler import ATScheduler
from atm.database.db import Database
from atm.services.history_service import HistoryService
from atm.services.task_service import TaskService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def create_app(
    config_override: dict[str, Any] | None = None,
    *,
    start_scheduler: bool = True,
    collector: ATCollector | None = None,
) -> tuple[Flask, SocketIO]:
    """Create and wire the ATM Flask application and SocketIO server."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    is_testing = bool(config_override and config_override.get("TESTING"))
    cfg_cls = load_config_class(auto_create=not is_testing)
    app.config.from_object(cfg_cls)
    if config_override:
        app.config.update(config_override)

    socketio = SocketIO(
        app,
        async_mode="threading",
        cors_allowed_origins=[],
        logger=False,
        engineio_logger=False,
    )

    db = Database(app.config["DATABASE_PATH"])
    event_bus = EventBus(socketio=socketio)
    task_service = TaskService(
        db=db,
        event_bus=event_bus,
        max_log_line_bytes=int(app.config.get("MAX_LOG_LINE_BYTES", 4096)),
        max_logs_per_task=int(app.config.get("MAX_LOGS_PER_TASK", 2000)),
    )
    history_service = HistoryService(db=db)
    at_collector = collector or ATCollector()
    scheduler = ATScheduler(
        collector=at_collector,
        task_service=task_service,
        event_bus=event_bus,
        poll_interval=float(app.config.get("POLL_INTERVAL_SECONDS", 5.0)),
    )

    # Expose components on app.extensions for lifecycle management & testing
    app.extensions["atm"] = {
        "db": db,
        "event_bus": event_bus,
        "task_service": task_service,
        "history_service": history_service,
        "collector": at_collector,
        "scheduler": scheduler,
        "socketio": socketio,
    }

    # Optional Basic Auth protection for Web UI & read-only API
    @app.before_request
    def _enforce_optional_basic_auth():
        if not app.config.get("AUTH_ENABLED", False):
            return None
        # Health check and token-authenticated agent ingest bypass Basic Auth
        if request.path in {"/api/health", "/api/agent/events"}:
            return None
        auth = request.authorization
        expected_user = str(app.config.get("AUTH_USERNAME", ""))
        expected_pass = str(app.config.get("AUTH_PASSWORD", ""))
        if (
            auth is None
            or not hmac.compare_digest(auth.username or "", expected_user)
            or not hmac.compare_digest(auth.password or "", expected_pass)
        ):
            return Response(
                "Authentication required.",
                401,
                {"WWW-Authenticate": 'Basic realm="ATM Monitor"'},
            )
        return None

    api_bp = create_api_blueprint(task_service, history_service, scheduler)
    app.register_blueprint(api_bp)

    @app.get("/")
    def index():
        return render_template("index.html")

    @socketio.on("connect")
    def _on_ws_connect():
        socketio.emit("system_status", scheduler.get_system_status(), to=request.sid)

    if start_scheduler:
        scheduler.start()

    return app, socketio


def main() -> None:
    app, socketio = create_app(start_scheduler=True)
    host = app.config.get("HOST", "127.0.0.1")
    port = int(app.config.get("PORT", 5000))
    debug = bool(app.config.get("DEBUG", False))
    try:
        socketio.run(
            app,
            host=host,
            port=port,
            debug=debug,
            use_reloader=False,
            allow_unsafe_werkzeug=True,
        )
    finally:
        atm_ext = app.extensions.get("atm", {})
        if "scheduler" in atm_ext:
            atm_ext["scheduler"].stop()
        if "db" in atm_ext:
            atm_ext["db"].close()


if __name__ == "__main__":
    main()
