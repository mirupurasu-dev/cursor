from __future__ import annotations

import json
from typing import Any

from x_autoposter.store import Store


def set_worker(store: Store, name: str, status: str, message: str | None = None) -> None:
    payload = {"status": status, "message": message or ""}
    store.set_meta(f"worker:{name}", json.dumps(payload, ensure_ascii=False))


def get_worker(store: Store, name: str) -> dict[str, Any]:
    raw = store.get_meta(f"worker:{name}")
    if not raw:
        return {"status": "idle", "message": ""}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"status": "unknown", "message": raw}
