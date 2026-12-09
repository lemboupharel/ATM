"""Unit tests for AT queue parsing and command extraction."""

from atm.core.collector import (
    detect_monitoring_mode,
    extract_command_from_at_c,
    parse_atq_line,
)


def test_parse_atq_ctime_format():
    line = "14\tMon Dec  7 20:30:00 2026 a ubuntu"
    job = parse_atq_line(line)
    assert job is not None
    assert job.at_job_id == "14"
    assert job.queue == "a"
    assert job.owner == "ubuntu"
    assert job.is_running_in_at is False
    assert job.scheduled_at.endswith("Z")


def test_parse_atq_running_queue_equals():
    line = "15\tMon Dec  7 20:31:00 2026 = root"
    job = parse_atq_line(line)
    assert job is not None
    assert job.at_job_id == "15"
    assert job.queue == "="
    assert job.is_running_in_at is True


def test_parse_atq_iso_format():
    line = "22\t2026-12-07 21:00 a admin"
    job = parse_atq_line(line)
    assert job is not None
    assert job.at_job_id == "22"
    assert job.owner == "admin"


def test_parse_atq_invalid_line_returns_none():
    assert parse_atq_line("") is None
    assert parse_atq_line("not a valid atq line") is None


def test_extract_command_from_at_c_heredoc():
    sample = """#!/bin/sh
# atrun uid=1000 gid=1000
umask 2
PATH=/usr/bin:/bin; export PATH
cd /home/ubuntu || {
    echo 'Execution directory inaccessible' >&2
    exit 1
}
${SHELL:-/bin/sh} << 'marcinDELIMITER6a1b2c3d'
/usr/local/bin/backup.sh --full
marcinDELIMITER6a1b2c3d
"""
    cmd = extract_command_from_at_c(sample)
    assert cmd == "/usr/local/bin/backup.sh --full"


def test_extract_command_from_at_c_without_heredoc():
    sample = """#!/bin/sh
umask 2
PATH=/usr/bin:/bin; export PATH
cd /home/ubuntu/atm || {
\t echo 'Execution directory inaccessible' >&2
\t exit 1
}
echo 'Standard AT job test' && date
"""
    cmd = extract_command_from_at_c(sample)
    assert cmd == "echo 'Standard AT job test' && date"


def test_detect_monitoring_mode_standard_vs_advanced():
    mode_std, cmd_std = detect_monitoring_mode("/usr/local/bin/cleanup.sh")
    assert mode_std == "standard"
    assert cmd_std == "/usr/local/bin/cleanup.sh"

    mode_adv, cmd_adv = detect_monitoring_mode(
        "/opt/atm/scripts/atm-run --name 'Website backup' -- /usr/local/bin/backup.sh"
    )
    assert mode_adv == "advanced"
    assert cmd_adv == "Website backup"

    mode_adv2, cmd_adv2 = detect_monitoring_mode(
        "/opt/atm/scripts/atm-run -- uname -a"
    )
    assert mode_adv2 == "advanced"
    assert cmd_adv2 == "uname -a"
