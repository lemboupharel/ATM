"""Automatic configuration loader for ATM server and runner.

If `config/config.py` does not exist yet, it is created automatically from
`config/config.example.py` with freshly generated random secrets (`chmod 600`),
so the user never has to configure tokens or keys manually.
"""

from __future__ import annotations

import importlib.util
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "config.py"
CONFIG_EXAMPLE = CONFIG_DIR / "config.example.py"


def ensure_local_config(config_path: Path = CONFIG_FILE) -> Path:
    """Create `config/config.py` with random secrets if it does not exist."""
    if config_path.exists():
        return config_path

    if not CONFIG_EXAMPLE.exists():
        raise RuntimeError(f"Missing template configuration: {CONFIG_EXAMPLE}")

    template = CONFIG_EXAMPLE.read_text(encoding="utf-8")
    rendered = template.replace(
        "change-me-in-production", secrets.token_hex(32)
    ).replace(
        "change-me-agent-token", secrets.token_hex(24)
    )

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(rendered, encoding="utf-8")
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass
    return config_path


def load_config_class(auto_create: bool = True) -> type:
    """Load `Config` from `config/config.py` (auto-creating it if needed)."""
    target = ensure_local_config() if auto_create else (
        CONFIG_FILE if CONFIG_FILE.exists() else CONFIG_EXAMPLE
    )
    spec = importlib.util.spec_from_file_location("atm_runtime_config", target)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load configuration module from {target}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Config


def get_runner_defaults() -> tuple[str, str]:
    """Return `(server_url, agent_token)` automatically from env or local config."""
    cfg = load_config_class(auto_create=True)
    host = getattr(cfg, "HOST", "127.0.0.1")
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    port = int(getattr(cfg, "PORT", 5000))

    server_url = os.environ.get("ATM_SERVER_URL", f"http://{connect_host}:{port}")
    token = os.environ.get("ATM_AGENT_TOKEN") or str(getattr(cfg, "AGENT_TOKEN", ""))
    return server_url, token
