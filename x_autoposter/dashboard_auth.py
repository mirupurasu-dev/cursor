from __future__ import annotations

import secrets
from pathlib import Path

from x_autoposter.config import AppConfig


def ensure_dashboard_token(cfg: AppConfig, data_dir: Path) -> str:
    if cfg.dashboard.secret_token:
        return cfg.dashboard.secret_token
    path = data_dir / "dashboard_token.txt"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    tok = secrets.token_urlsafe(24)
    path.write_text(tok + "\n", encoding="utf-8")
    return tok
