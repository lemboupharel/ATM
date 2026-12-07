"""REST API endpoints for ATM (read-only public API + authenticated agent ingest)."""

from __future__ import annotations

import hmac
from flask import Blueprint, current_app, jsonify, request

from atm import __version__
from atm.core.scheduler import ATScheduler
from atm.database.models import utc_now_iso
from atm.services.history_service import HistoryService
from atm.services.task_service import TaskService, ValidationError


def create_api_blueprint(
    task_service: TaskService,
    history_service: HistoryService,
    scheduler: ATScheduler,
) -> Blueprint:
    api = Blueprint("api", __name__, url_prefix="/api")

    @api.errorhandler(ValidationError)
    def handle_validation_error(err: ValidationError):
        return jsonify({"error": str(err)}), 400

    @api.get("/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "service": "atm",
                "version": __version__,
                "timestamp": utc_now_iso(),
            }
        )

    @api.get("/tasks")
    def list_tasks():
        status = request.args.get("status") or None
        mode = request.args.get("mode") or None
        raw_limit = request.args.get("limit", "100")
        try:
            limit = int(raw_limit)
        except ValueError as exc:
            raise ValidationError("Query parameter 'limit' must be an integer.") from exc

        tasks = task_service.list_tasks(status=status, mode=mode, limit=limit)
        stats = task_service.get_stats()
        return jsonify({"tasks": tasks, "stats": stats})

    @api.get("/tasks/<int:task_id>")
    def get_task(task_id: int):
        raw_log_limit = request.args.get("log_limit", "500")
        try:
            log_limit = int(raw_log_limit)
        except ValueError as exc:
            raise ValidationError("Query parameter 'log_limit' must be an integer.") from exc

        task = task_service.get_task_with_logs(task_id, log_limit=log_limit)
        if task is None:
            return jsonify({"error": f"Task {task_id} not found."}), 404
        return jsonify(task)

    @api.get("/history")
    def get_history():
        search = request.args.get("search") or None
        status = request.args.get("status") or None
        mode = request.args.get("mode") or None
        date_from = request.args.get("from") or None
        date_to = request.args.get("to") or None

        try:
            limit = int(request.args.get("limit", "100"))
            offset = int(request.args.get("offset", "0"))
        except ValueError as exc:
            raise ValidationError("Query parameters 'limit' and 'offset' must be integers.") from exc

        result = history_service.list_history(
            search=search,
            status=status,
            mode=mode,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )
        return jsonify(result)

    @api.get("/system/status")
    def system_status():
        status_data = scheduler.get_system_status()
        status_data["stats"] = task_service.get_stats()
        return jsonify(status_data)

    @api.post("/agent/events")
    def ingest_agent_event():
        expected_token = str(current_app.config.get("AGENT_TOKEN", ""))
        provided_token = request.headers.get("X-ATM-Token", "")
        if not expected_token or not hmac.compare_digest(provided_token, expected_token):
            return jsonify({"error": "Unauthorized agent token."}), 401

        payload = request.get_json(silent=True)
        if payload is None:
            return jsonify({"error": "Expected valid JSON body."}), 400

        result = task_service.handle_agent_event(payload)
        return jsonify(result), 200

    return api
