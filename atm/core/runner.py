"""ATM Runner – Mode 2 (Advanced Monitoring) wrapper for Linux AT jobs.

Usage example with `at`:
    echo "python3 -m atm.core.runner --name 'Website backup' -- /usr/local/bin/backup.sh" | at 19:30

The runner executes the target command, streams stdout/stderr line-by-line to
the ATM backend over HTTP (authenticated with X-ATM-Token), records start/end
timestamps and exit code, and exits with the wrapped command's exact exit code.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from typing import Any

from atm.config import get_runner_defaults
from atm.database.models import utc_now_iso


class ATMReporter:
    """Lightweight stdlib HTTP client for posting runner events to ATM backend."""

    def __init__(
        self,
        server_url: str,
        token: str,
        timeout: float = 5.0,
    ) -> None:
        self.endpoint = server_url.rstrip("/") + "/api/agent/events"
        self.token = token
        self.timeout = timeout

    def send_event(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-ATM-Token": self.token,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            # Never fail the user's actual job just because ATM backend is down.
            sys.stderr.write(f"[atm-runner] warning: failed to report event: {exc}\n")
            return None


def run_tracked_command(
    command_args: list[str],
    *,
    name: str | None = None,
    at_job_id: str | None = None,
    server_url: str = "http://127.0.0.1:5000",
    token: str = "",
    reporter: ATMReporter | None = None,
) -> int:
    """Execute `command_args` while streaming lifecycle & output events to ATM."""
    if not command_args:
        raise ValueError("No command provided to run.")

    client = reporter or ATMReporter(server_url=server_url, token=token)
    display_command = name or " ".join(command_args)
    started_at = utc_now_iso()

    start_resp = client.send_event(
        {
            "event": "task_started",
            "at_job_id": at_job_id,
            "command": display_command,
            "timestamp": started_at,
            "monitoring_mode": "advanced",
        }
    )
    task_id = start_resp.get("task_id") if isinstance(start_resp, dict) else None

    try:
        proc = subprocess.Popen(
            command_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except OSError as exc:
        err_msg = f"Failed to launch command: {exc}"
        sys.stderr.write(err_msg + "\n")
        if task_id is not None:
            client.send_event(
                {
                    "event": "task_output",
                    "task_id": task_id,
                    "stream": "stderr",
                    "message": err_msg,
                    "timestamp": utc_now_iso(),
                }
            )
            client.send_event(
                {
                    "event": "task_failed",
                    "task_id": task_id,
                    "exit_code": 127,
                    "timestamp": utc_now_iso(),
                }
            )
        return 127

    def _pump(stream_obj: Any, stream_name: str, mirror: Any) -> None:
        if stream_obj is None:
            return
        try:
            for line in iter(stream_obj.readline, ""):
                mirror.write(line)
                mirror.flush()
                clean = line.rstrip("\r\n")
                if task_id is not None:
                    client.send_event(
                        {
                            "event": "task_output",
                            "task_id": task_id,
                            "stream": stream_name,
                            "message": clean,
                            "timestamp": utc_now_iso(),
                        }
                    )
        finally:
            stream_obj.close()

    t_out = threading.Thread(
        target=_pump, args=(proc.stdout, "stdout", sys.stdout), daemon=True
    )
    t_err = threading.Thread(
        target=_pump, args=(proc.stderr, "stderr", sys.stderr), daemon=True
    )
    t_out.start()
    t_err.start()

    exit_code = proc.wait()
    t_out.join()
    t_err.join()

    if task_id is not None:
        event_name = "task_completed" if exit_code == 0 else "task_failed"
        client.send_event(
            {
                "event": event_name,
                "task_id": task_id,
                "exit_code": exit_code,
                "timestamp": utc_now_iso(),
            }
        )

    return exit_code


def main(argv: list[str] | None = None) -> int:
    default_server, default_token = get_runner_defaults()

    parser = argparse.ArgumentParser(
        prog="atm-run",
        description="Run a command with ATM real-time execution tracking (Mode 2).",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="Human-readable task name shown in the ATM dashboard.",
    )
    parser.add_argument(
        "--at-job-id",
        default=os.environ.get("ATM_AT_JOB_ID"),
        help="Optional Linux AT job ID to correlate with a scheduled queue entry.",
    )
    parser.add_argument(
        "--server",
        default=default_server,
        help=f"ATM backend base URL (auto-detected: {default_server}).",
    )
    parser.add_argument(
        "--token",
        default=default_token,
        help="Shared ATM agent token (auto-loaded from config/config.py).",
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command and arguments to execute (prefix with --).",
    )

    args = parser.parse_args(argv)
    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        parser.error("A command is required after '--', e.g.: atm-run -- echo hello")

    return run_tracked_command(
        cmd,
        name=args.name,
        at_job_id=args.at_job_id,
        server_url=args.server,
        token=args.token,
    )


if __name__ == "__main__":
    raise SystemExit(main())
