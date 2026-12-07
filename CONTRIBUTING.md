# Contributing to ATM

Thank you for your interest in contributing to **ATM – AT Monitor**!

## Development Setup

```bash
git clone https://github.com/<your-username>/ATM.git
cd ATM
./scripts/start.sh
```

`./scripts/start.sh` automatically creates `.venv`, installs dependencies from `requirements.txt`, generates a local `config/config.py` (git-ignored), and starts the server at `http://127.0.0.1:5000`.

## Running Tests

```bash
.venv/bin/pytest -v
```

## Guidelines

- **Keep ATM read-only by design**: never add arbitrary shell command execution from the web UI or public API, and never modify internal `at` spool files.
- **Do not fabricate task outcomes**: standard (`atq`-only) tasks whose exit code cannot be observed must transition to `unknown`, never `completed`.
- **Never commit secrets or local databases**: `config/config.py`, `.env`, and `data/` are intentionally ignored in `.gitignore`.
- **Add tests** for any new collector parsing logic, API endpoints, or runner behavior.

## Pull Requests

1. Fork the repository and create a feature branch (`git checkout -b feat/my-feature`).
2. Ensure `.venv/bin/pytest -v` passes with zero failures.
3. Open a pull request describing the change and why it is useful.
