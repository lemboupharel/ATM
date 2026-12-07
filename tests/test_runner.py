"""Unit tests for the Mode 2 ATM Runner CLI."""

from pathlib import Path
import sys

from atm.config import ensure_local_config
from atm.core.runner import ATMReporter, run_tracked_command


class FakeReporter(ATMReporter):
    def __init__(self) -> None:
        super().__init__(server_url="http://127.0.0.1:5000", token="test")
        self.events: list[dict] = []

    def send_event(self, payload: dict) -> dict:
        self.events.append(payload)
        if payload.get("event") == "task_started":
            return {"status": "ok", "task_id": 42}
        return {"status": "ok"}


def test_runner_captures_stdout_stderr_and_zero_exit():
    reporter = FakeReporter()
    code = run_tracked_command(
        [
            sys.executable,
            "-c",
            "import sys; print('hello out'); print('hello err', file=sys.stderr)",
        ],
        name="Sample diagnostic",
        reporter=reporter,
    )

    assert code == 0
    names = [e["event"] for e in reporter.events]
    assert names[0] == "task_started"
    assert names[-1] == "task_completed"
    assert reporter.events[-1]["exit_code"] == 0

    outputs = [e for e in reporter.events if e["event"] == "task_output"]
    assert any(o["stream"] == "stdout" and o["message"] == "hello out" for o in outputs)
    assert any(o["stream"] == "stderr" and o["message"] == "hello err" for o in outputs)


def test_runner_reports_failure_and_preserves_exit_code():
    reporter = FakeReporter()
    code = run_tracked_command(
        [sys.executable, "-c", "import sys; sys.exit(3)"],
        name="Failing job",
        reporter=reporter,
    )

    assert code == 3
    assert reporter.events[-1]["event"] == "task_failed"
    assert reporter.events[-1]["exit_code"] == 3


def test_auto_config_generates_secrets_without_manual_setup(tmp_path: Path):
    cfg_file = tmp_path / "config.py"
    created = ensure_local_config(cfg_file)
    assert created == cfg_file
    text = cfg_file.read_text(encoding="utf-8")
    assert "change-me-in-production" not in text
    assert "change-me-agent-token" not in text

