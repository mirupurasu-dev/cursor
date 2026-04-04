from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from x_autoposter.web import app


def test_home_shows_login_without_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = {
        "data_dir": str(tmp_path / "data"),
        "accounts": [{"id": "default", "label": "t", "user_data_dir": str(tmp_path / "prof")}],
    }
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    monkeypatch.setenv("X_AUTOPOSTER_CONFIG_PATH", str(p))

    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert "トークン" in r.text
