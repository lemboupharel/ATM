"""Linux `at` queue collector and `atd` service status checker.

Strictly read-only: uses `atq` and `at -c <id>` without modifying any internal
`at` spool files.
"""

from __future__ import annotations

import getpass
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Standard Ubuntu/Debian atq format:
# 12	Mon Dec  7 20:30:00 2026 a ubuntu
_ATQ_CTIME_RE = re.compile(
    r"^\s*(\d+)\s+"
    r"([A-Za-z]{3}\s+[A-Za-z]{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+\d{4})\s+"
    r"([A-Za-z=])\s+(\S+)\s*$"
)

# Alternate ISO-like atq format:
# 12	2026-12-07 20:30 a ubuntu
_ATQ_ISO_RE = re.compile(
    r"^\s*(\d+)\s+"
    r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?)\s+"
    r"([A-Za-z=])\s+(\S+)\s*$"
)

_HEREDOC_START_RE = re.compile(r"<<\s*['\"]?(marcinDELIMITER[0-9a-fA-F]+)['\"]?")
_RUNNER_MARKERS = ("atm.core.runner", "atm-run")


@dataclass(slots=True)
class ATJob:
    at_job_id: str
    scheduled_at: str
    queue: str
    owner: str
    command: str
    monitoring_mode: str = "standard"

    @property
    def is_running_in_at(self) -> bool:
        return self.queue == "="


def _local_dt_to_utc_iso(dt: datetime) -> str:
    local_tz = datetime.now().astimezone().tzinfo
    aware = dt.replace(tzinfo=local_tz)
    return aware.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def parse_atq_line(line: str) -> ATJob | None:
    """Parse a single line of `atq` output into an ATJob."""
    raw = line.strip()
    if not raw:
        return None

    match = _ATQ_CTIME_RE.match(raw)
    if match:
        job_id, date_str, queue, owner = match.groups()
        normalized_date = " ".join(date_str.split())
        try:
            dt = datetime.strptime(normalized_date, "%a %b %d %H:%M:%S %Y")
            scheduled_iso = _local_dt_to_utc_iso(dt)
        except ValueError:
            scheduled_iso = date_str
        return ATJob(
            at_job_id=job_id,
            scheduled_at=scheduled_iso,
            queue=queue,
            owner=owner,
            command=f"AT job #{job_id}",
        )

    match = _ATQ_ISO_RE.match(raw)
    if match:
        job_id, date_str, queue, owner = match.groups()
        fmt = "%Y-%m-%d %H:%M:%S" if len(date_str) == 19 else "%Y-%m-%d %H:%M"
        try:
            dt = datetime.strptime(date_str, fmt)
            scheduled_iso = _local_dt_to_utc_iso(dt)
        except ValueError:
            scheduled_iso = date_str
        return ATJob(
            at_job_id=job_id,
            scheduled_at=scheduled_iso,
            queue=queue,
            owner=owner,
            command=f"AT job #{job_id}",
        )

    return None


def extract_command_from_at_c(script_output: str, max_length: int = 500) -> str:
    """Extract the user command block from `at -c <job_id>` output."""
    if not script_output:
        return ""

    lines = script_output.splitlines()
    delimiter: str | None = None
    body_start_idx: int | None = None

    for idx, line in enumerate(lines):
        m = _HEREDOC_START_RE.search(line)
        if m:
            delimiter = m.group(1)
            body_start_idx = idx + 1

    extracted: list[str] = []
    if body_start_idx is not None:
        for line in lines[body_start_idx:]:
            if delimiter and line.strip() == delimiter:
                break
            stripped = line.strip()
            if stripped:
                extracted.append(stripped)
    else:
        # Fallback (e.g. Arch/non-Debian `at` without heredoc):
        # skip past the `cd <dir> || { ... }` guard block.
        start_idx = 0
        for idx, line in enumerate(lines):
            if line.strip().startswith("cd "):
                start_idx = idx + 1
                if "{" in line:
                    for close_idx in range(idx + 1, len(lines)):
                        if lines[close_idx].strip() == "}":
                            start_idx = close_idx + 1
                            break
        candidate_lines = lines[start_idx:] if start_idx > 0 else lines[-5:]
        for line in candidate_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith(("export ", "umask ", "#!", "marcinDELIMITER")):
                extracted.append(stripped)

    command = " && ".join(extracted) if extracted else ""
    if len(command) > max_length:
        command = command[: max_length - 3] + "..."
    return command


def detect_monitoring_mode(command: str) -> tuple[str, str]:
    """Return (monitoring_mode, display_command) for a parsed AT command."""
    if not command:
        return "standard", command

    is_advanced = any(marker in command for marker in _RUNNER_MARKERS)
    if not is_advanced:
        return "standard", command

    # Try to extract a friendly --name value, or the wrapped command after `--`,
    # so it matches `runner.py`'s display_command for automatic correlation.
    try:
        tokens = shlex.split(command)
        for idx, token in enumerate(tokens):
            if token == "--name" and idx + 1 < len(tokens):
                return "advanced", tokens[idx + 1]
            if token.startswith("--name="):
                return "advanced", token.split("=", 1)[1]
        if "--" in tokens:
            dash_idx = tokens.index("--")
            wrapped = " ".join(tokens[dash_idx + 1 :]).strip()
            if wrapped:
                return "advanced", wrapped
    except ValueError:
        pass

    return "advanced", command


class ATCollector:
    """Collects scheduled AT jobs and checks `atd` service availability."""

    def __init__(self, command_timeout: float = 5.0) -> None:
        self.command_timeout = command_timeout

    def _run(self, args: list[str]) -> subprocess.CompletedProcess[str] | None:
        if not shutil.which(args[0]):
            return None
        try:
            return subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=self.command_timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def get_job_command(self, job_id: str) -> str:
        """Read-only inspection of an AT job's command using `at -c <id>`."""
        if not job_id.isdigit():
            return ""
        res = self._run(["at", "-c", job_id])
        if res is None or res.returncode != 0:
            return ""
        return extract_command_from_at_c(res.stdout)

    def collect_jobs(self) -> list[ATJob]:
        """Return all jobs currently present in `atq`."""
        res = self._run(["atq"])
        if res is None or res.returncode != 0:
            return []

        jobs: list[ATJob] = []
        for line in res.stdout.splitlines():
            job = parse_atq_line(line)
            if job is None:
                continue
            raw_cmd = self.get_job_command(job.at_job_id)
            if raw_cmd:
                mode, display_cmd = detect_monitoring_mode(raw_cmd)
                job.monitoring_mode = mode
                job.command = display_cmd or raw_cmd
            jobs.append(job)
        return jobs

    def check_atd_status(self) -> dict[str, Any]:
        """Check whether the Linux `atd` daemon is active."""
        atq_available = shutil.which("atq") is not None

        res = self._run(["systemctl", "is-active", "atd"])
        if res is not None:
            state = res.stdout.strip() or res.stderr.strip() or "unknown"
            if res.returncode == 0 and state == "active":
                return {
                    "running": True,
                    "status": "active",
                    "atq_available": atq_available,
                    "details": "atd systemd service is active",
                }
            if state in {"inactive", "failed", "dead", "activating", "deactivating"}:
                return {
                    "running": False,
                    "status": state,
                    "atq_available": atq_available,
                    "details": f"atd systemd service is {state}",
                }

        # Fallback to pgrep if systemd is not running (e.g. containers / WSL)
        pgrep_res = self._run(["pgrep", "-x", "atd"])
        if pgrep_res is not None:
            if pgrep_res.returncode == 0:
                return {
                    "running": True,
                    "status": "active",
                    "atq_available": atq_available,
                    "details": "atd process detected via pgrep",
                }
            return {
                "running": False,
                "status": "inactive",
                "atq_available": atq_available,
                "details": "atd process not running",
            }

        return {
            "running": False,
            "status": "unknown",
            "atq_available": atq_available,
            "details": "Unable to determine atd daemon status",
        }

    def read_at_job_mail_output(
        self, at_job_id: str, owner: str | None = None, max_bytes: int = 262_144
    ) -> str | None:
        """Read-only lookup of `atd` mail output for `at_job_id` in local mbox."""
        if not at_job_id or not at_job_id.isdigit():
            return None

        user = owner or getpass.getuser()
        candidates = (
            Path("/var/mail") / user,
            Path("/var/spool/mail") / user,
        )
        subject_re = re.compile(
            rf"^Subject:\s*Output from your job\s+{re.escape(at_job_id)}\b",
            re.IGNORECASE | re.MULTILINE,
        )

        for mbox_path in candidates:
            if not mbox_path.is_file() or not os.access(mbox_path, os.R_OK):
                continue
            try:
                size = mbox_path.stat().st_size
                with mbox_path.open("rb") as fh:
                    if size > max_bytes:
                        fh.seek(size - max_bytes)
                    raw = fh.read().decode("utf-8", errors="replace")
            except OSError:
                continue

            # Split mbox into messages starting with "From "
            messages = re.split(r"(?m)^From ", raw)
            for msg in reversed(messages):
                if subject_re.search(msg):
                    parts = re.split(r"\r?\n\r?\n", msg, maxsplit=1)
                    if len(parts) == 2:
                        body = parts[1].strip()
                        if body:
                            return body
        return None

    def check_atd_journal_errors(self, at_job_id: str) -> str | None:
        """Best-effort read-only check of `journalctl -u atd` for job errors."""
        if not at_job_id or not at_job_id.isdigit():
            return None
        res = self._run(
            ["journalctl", "-u", "atd", "--no-pager", "-n", "30", "--output=short-iso"]
        )
        if res is None or res.returncode != 0 or not res.stdout:
            return None

        error_markers = (
            "execution directory inaccessible",
            "cannot open",
            "failed to",
            "permission denied",
            "error",
        )
        for line in reversed(res.stdout.splitlines()):
            low = line.lower()
            if (f"job {at_job_id}" in low or f"a{at_job_id}" in low) and any(
                m in low for m in error_markers
            ):
                return line.strip()
        return None
