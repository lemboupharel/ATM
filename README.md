<p align="center">
  <img src="atm/static/img/atm-logo.jpg" alt="ATM Logo" width="84" style="border-radius: 14px;">
</p>

<h1 align="center">ATM – AT Monitor</h1>

<p align="center">
  <strong>Monitor your Linux <code>at</code> jobs. Simply.</strong><br>
  A lightweight, real-time web dashboard for monitoring scheduled Linux <code>at</code> jobs, tracking executions, and viewing task logs and history.
</p>

## Features (v1.0 MVP)

- **Dual monitoring modes**:
  - **Mode 1 – Standard (`atq`)**: Automatically discovers scheduled `at` jobs in read-only mode without modifying any existing scripts or `at` spool files. When a standard job leaves the queue, ATM marks it as `unknown` rather than fabricating a false success status.
  - **Mode 2 – Advanced (`atm-run`)**: Wrap any `at` job with `scripts/atm-run` (or `python -m atm.core.runner`) to stream `stdout`/`stderr` in real time, measure execution duration, and capture the exact exit code (`completed` vs `failed`).
- **Real-time WebSocket dashboard**: Live task status updates and streaming execution output powered by Flask-SocketIO.
- **Persistent SQLite history**: Search by task ID or command, filter by status, monitoring mode, or date range, and inspect full logs.
- **Dark-mode server monitoring UI**: Responsive layout with accessible data tables and a task detail modal.
- **Read-only by design**: ATM never replaces `at` and never allows arbitrary command execution from the browser.

## Requirements

- Linux (tested for Ubuntu 22.04 / 24.04 LTS)
- Python 3.10+
- `at` / `atd` (`sudo apt install at && sudo systemctl enable --now atd`)

## Quick Start (Zero Configuration, One Command)

```bash
./scripts/start.sh
```

On the first run, `./scripts/start.sh` automatically creates `.venv`, installs dependencies, generates `config/config.py` with local random secrets (`chmod 600`), initializes SQLite, and launches the dashboard at `http://127.0.0.1:5000`.

## Using Both Monitoring Modes

### Mode 1 – Standard Monitoring (Zero Changes)

Schedule jobs normally with `at`:

```bash
echo "/usr/local/bin/cleanup.sh" | at now + 2 minutes
```

ATM detects the job via `atq`, displays its ID, scheduled time, and command, and marks it `unknown` once it leaves the queue (since `atq` does not expose exit codes or output).

### Mode 2 – Advanced Monitoring (Exact Status, Exit Code & Live Logs)

Schedule tracked `at` jobs in one command with `scripts/atm-at` (it wraps your command with `atm-run` automatically and requires no token setup):

```bash
./scripts/atm-at --name "Website backup" "19:30" -- /usr/local/bin/backup.sh
# or without --name:
./scripts/atm-at "now + 1 minute" -- uname -a
```

You can also run `scripts/atm-run` directly without waiting for `at`:

```bash
./scripts/atm-run --name "Server diagnostic" -- uname -a
```

## API Endpoints

| Method | Route | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Backend health check |
| `GET` | `/api/tasks` | List tracked tasks and summary statistics |
| `GET` | `/api/tasks/<id>` | Detailed task metadata and logs |
| `GET` | `/api/history` | Searchable, filterable execution history |
| `GET` | `/api/system/status` | `atd` service status, agent sync status, and stats |
| `POST` | `/api/agent/events` | Authenticated (`X-ATM-Token`) event ingest for Mode 2 |

### WebSocket Events

`task_scheduled`, `task_started`, `task_output`, `task_completed`, `task_failed`, `task_updated`, `system_status`.

## Configuration & Security

Copy `config/config.example.py` to `config/config.py` (or use `ATM_*` environment variables):

- `ATM_HOST` / `ATM_PORT`: Bind address (defaults to `127.0.0.1:5000`)
- `ATM_SECRET_KEY`: Flask secret key
- `ATM_AGENT_TOKEN`: Shared secret required in `X-ATM-Token` for `/api/agent/events`
- `ATM_DB_PATH`: Path to SQLite database (defaults to `data/atm.db`)
- `ATM_POLL_INTERVAL`: `atq` polling interval in seconds (default `5`)
- `ATM_AUTH_ENABLED`, `ATM_AUTH_USERNAME`, `ATM_AUTH_PASSWORD`: Enable HTTP Basic Auth before exposing ATM beyond `localhost`

In production, run ATM under a dedicated least-privilege Linux user and place it behind an HTTPS reverse proxy (e.g. Nginx or Caddy).

## Running Tests

```bash
.venv/bin/pytest -v
```

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

## License

MIT – see [LICENSE](LICENSE).
