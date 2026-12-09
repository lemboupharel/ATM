"""Integration tests for Flask API, Mode 1 sync, Mode 2 events, and security."""

import base64

import pytest

from atm.app import create_app
from atm.core.collector import ATCollector, ATJob


class FakeCollector(ATCollector):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[ATJob] = []
        self.atd_running: bool = True
        self.mail_outputs: dict[str, str] = {}
        self.journal_errors: dict[str, str] = {}

    def collect_jobs(self) -> list[ATJob]:
        return list(self.jobs)

    def check_atd_status(self) -> dict:
        return {
            "running": self.atd_running,
            "status": "active" if self.atd_running else "inactive",
            "atq_available": True,
            "details": "mocked atd active" if self.atd_running else "mocked atd inactive",
        }

    def read_at_job_mail_output(self, at_job_id: str, owner: str | None = None, max_bytes: int = 262_144) -> str | None:
        return self.mail_outputs.get(at_job_id)

    def check_atd_journal_errors(self, at_job_id: str) -> str | None:
        return self.journal_errors.get(at_job_id)


@pytest.fixture()
def app_bundle():
    collector = FakeCollector()
    app, socketio = create_app(
        config_override={
            "TESTING": True,
            "DATABASE_PATH": ":memory:",
            "AGENT_TOKEN": "secret-test-token",
            "AUTH_ENABLED": False,
        },
        start_scheduler=False,
        collector=collector,
    )
    yield app, socketio, collector
    app.extensions["atm"]["db"].close()


def test_health_and_system_status(app_bundle):
    app, _, _ = app_bundle
    client = app.test_client()

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "ok"

    scheduler = app.extensions["atm"]["scheduler"]
    scheduler.sync_once()

    status = client.get("/api/system/status")
    assert status.status_code == 200
    body = status.get_json()
    assert body["atd"]["running"] is True
    assert "stats" in body


def test_standard_mode_executed_cancelled_and_unknown_transitions(app_bundle):
    app, _, collector = app_bundle
    scheduler = app.extensions["atm"]["scheduler"]
    client = app.test_client()

    # 1. Job scheduled in the past (reached execution time) while atd is active -> completed + mail output
    collector.atd_running = True
    collector.mail_outputs["101"] = "Cleanup finished OK"
    collector.jobs = [
        ATJob(
            at_job_id="101",
            scheduled_at="2020-01-01T00:00:00Z",
            queue="a",
            owner="ubuntu",
            command="/usr/local/bin/cleanup.sh",
            monitoring_mode="standard",
        )
    ]
    scheduler.sync_once()
    task_101 = client.get("/api/tasks").get_json()["tasks"][0]["id"]

    collector.jobs = []
    scheduler.sync_once()

    detail_101 = client.get(f"/api/tasks/{task_101}").get_json()
    assert detail_101["status"] == "completed"
    assert detail_101["exit_code"] is None
    assert any(l["message"] == "Cleanup finished OK" and l["stream"] == "stdout" for l in detail_101["logs"])

    # 2. Job removed well before its future scheduled time (atrm) -> cancelled
    collector.jobs = [
        ATJob(
            at_job_id="102",
            scheduled_at="2099-01-01T00:00:00Z",
            queue="a",
            owner="ubuntu",
            command="echo future",
            monitoring_mode="standard",
        )
    ]
    scheduler.sync_once()
    task_102 = [t for t in client.get("/api/tasks").get_json()["tasks"] if t["at_job_id"] == "102"][0]["id"]

    collector.jobs = []
    scheduler.sync_once()

    detail_102 = client.get(f"/api/tasks/{task_102}").get_json()
    assert detail_102["status"] == "cancelled"

    # 3. Job leaves queue while atd is inactive -> unknown
    collector.atd_running = False
    collector.jobs = [
        ATJob(
            at_job_id="103",
            scheduled_at="2020-01-01T00:00:00Z",
            queue="a",
            owner="ubuntu",
            command="echo mystery",
            monitoring_mode="standard",
        )
    ]
    scheduler.sync_once()
    task_103 = [t for t in client.get("/api/tasks").get_json()["tasks"] if t["at_job_id"] == "103"][0]["id"]

    collector.jobs = []
    scheduler.sync_once()

    detail_103 = client.get(f"/api/tasks/{task_103}").get_json()
    assert detail_103["status"] == "unknown"


def test_agent_events_require_valid_token(app_bundle):
    app, _, _ = app_bundle
    client = app.test_client()

    # Missing token
    r1 = client.post("/api/agent/events", json={"event": "task_started", "command": "x"})
    assert r1.status_code == 401

    # Wrong token
    r2 = client.post(
        "/api/agent/events",
        headers={"X-ATM-Token": "wrong"},
        json={"event": "task_started", "command": "x"},
    )
    assert r2.status_code == 401


def test_advanced_mode_lifecycle_and_history_filtering(app_bundle):
    app, _, _ = app_bundle
    client = app.test_client()
    headers = {"X-ATM-Token": "secret-test-token"}

    emitted: list[tuple[str, dict]] = []
    app.extensions["atm"]["event_bus"].add_listener(
        lambda name, payload: emitted.append((name, payload))
    )

    # Start task
    r_start = client.post(
        "/api/agent/events",
        headers=headers,
        json={
            "event": "task_started",
            "at_job_id": "205",
            "command": "Website backup",
            "timestamp": "2026-12-07T19:30:00Z",
        },
    )
    assert r_start.status_code == 200
    task_id = r_start.get_json()["task_id"]

    # Stream stdout and stderr
    r_out = client.post(
        "/api/agent/events",
        headers=headers,
        json={
            "event": "task_output",
            "task_id": task_id,
            "stream": "stdout",
            "message": "Creating archive...",
            "timestamp": "2026-12-07T19:30:02Z",
        },
    )
    assert r_out.status_code == 200

    # Complete task
    r_done = client.post(
        "/api/agent/events",
        headers=headers,
        json={
            "event": "task_completed",
            "task_id": task_id,
            "exit_code": 0,
            "timestamp": "2026-12-07T19:30:05Z",
        },
    )
    assert r_done.status_code == 200

    # Verify detail endpoint
    detail = client.get(f"/api/tasks/{task_id}").get_json()
    assert detail["status"] == "completed"
    assert detail["exit_code"] == 0
    assert detail["monitoring_mode"] == "advanced"
    assert detail["duration_seconds"] == 5.0
    assert any(l["message"] == "Creating archive..." for l in detail["logs"])

    # Verify history filtering
    hist = client.get("/api/history?search=AT-205&status=completed").get_json()
    assert hist["total"] == 1
    assert hist["items"][0]["id"] == task_id

    # Verify emitted WebSocket events
    event_names = [e[0] for e in emitted]
    assert event_names == ["task_started", "task_output", "task_completed"]


def test_advanced_mode_auto_correlates_scheduled_at_job_without_at_job_id(app_bundle):
    app, _, collector = app_bundle
    scheduler = app.extensions["atm"]["scheduler"]
    client = app.test_client()
    headers = {"X-ATM-Token": "secret-test-token"}

    # 1. Job is scheduled via `at` and discovered by `atq`
    collector.jobs = [
        ATJob(
            at_job_id="26",
            scheduled_at="2026-12-09T11:20:00Z",
            queue="a",
            owner="ubuntu",
            command="Website backup",
            monitoring_mode="advanced",
        )
    ]
    scheduler.sync_once()
    scheduled_id = client.get("/api/tasks").get_json()["tasks"][0]["id"]

    # 2. `atd` executes `atm-run` without ATM_AT_JOB_ID -> must correlate to AT-26!
    r_start = client.post(
        "/api/agent/events",
        headers=headers,
        json={
            "event": "task_started",
            "command": "Website backup",
            "timestamp": "2026-12-09T11:20:00Z",
        },
    )
    assert r_start.status_code == 200
    assert r_start.get_json()["task_id"] == scheduled_id

    # 3. Job finishes and leaves `atq`
    client.post(
        "/api/agent/events",
        headers=headers,
        json={
            "event": "task_completed",
            "task_id": scheduled_id,
            "exit_code": 0,
            "timestamp": "2026-12-09T11:20:03Z",
        },
    )
    collector.jobs = []
    scheduler.sync_once()

    tasks = client.get("/api/tasks").get_json()["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["id"] == scheduled_id
    assert tasks[0]["at_job_id"] == "26"
    assert tasks[0]["status"] == "completed"
    assert tasks[0]["exit_code"] == 0


def test_optional_basic_auth_protects_dashboard_and_api():
    app, _ = create_app(
        config_override={
            "TESTING": True,
            "DATABASE_PATH": ":memory:",
            "AGENT_TOKEN": "tok",
            "AUTH_ENABLED": True,
            "AUTH_USERNAME": "admin",
            "AUTH_PASSWORD": "strong-password",
        },
        start_scheduler=False,
    )
    client = app.test_client()

    # /api/health stays accessible
    assert client.get("/api/health").status_code == 200
    # Dashboard & tasks require Basic Auth
    assert client.get("/").status_code == 401
    assert client.get("/api/tasks").status_code == 401

    creds = base64.b64encode(b"admin:strong-password").decode("ascii")
    ok = client.get("/api/tasks", headers={"Authorization": f"Basic {creds}"})
    assert ok.status_code == 200
    app.extensions["atm"]["db"].close()
