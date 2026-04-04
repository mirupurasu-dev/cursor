from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
import uvicorn

from x_autoposter.config import EnvSettings, load_config
from x_autoposter.dashboard_auth import ensure_dashboard_token
from x_autoposter.playwright_ops import open_login, scan_timeline
from x_autoposter.scheduler import (
    dry_run_next,
    enqueue_growth_if_allowed,
    run_next_due,
)
from x_autoposter.store import Store
from x_autoposter.worker_state import set_worker

app = typer.Typer(no_args_is_help=True, help="X autoposter (Playwright, local dashboard)")


def _cfg_path() -> Path:
    env = EnvSettings()
    return env.config_path or Path("config.yaml")


def _load() -> tuple:
    cfg = load_config(_cfg_path())
    data = cfg.resolve_data_dir()
    store = Store(data)
    store.init_db()
    return cfg, store


@app.command()
def login(
    account: Optional[str] = typer.Option(None, "--account", "-a", help="account id from config"),
) -> None:
    """Open X login in a persistent browser profile (pause for manual sign-in)."""
    cfg, _ = _load()
    open_login(cfg, account)


@app.command("run-once")
def run_once(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """Execute the next due post job once."""
    cfg, store = _load()
    set_worker(store, "post", "running", "run-once")
    try:
        msg = run_next_due(cfg, store, account_id=account, dry_run=dry_run)
        typer.echo(msg)
    finally:
        set_worker(store, "post", "idle", "")


@app.command()
def daemon(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
    interval: int = typer.Option(60, "--interval", "-i", help="poll seconds"),
) -> None:
    """Poll and run due jobs periodically (Ctrl+C to stop)."""
    import time

    cfg, store = _load()
    typer.echo(f"daemon polling every {interval}s; account filter={account}")
    while True:
        try:
            set_worker(store, "post", "idle", "polling")
            msg = run_next_due(cfg, store, account_id=account, dry_run=False)
            if msg != "no pending jobs":
                typer.echo(msg)
        except Exception as e:
            store.log("ERROR", f"daemon: {e}")
            typer.echo(f"error: {e}", err=True)
        time.sleep(interval)


@app.command()
def schedule(
    text: str = typer.Argument(..., help="post body"),
    account: Optional[str] = typer.Option(None, "--account", "-a"),
    at: Optional[str] = typer.Option(
        None,
        "--at",
        help="ISO datetime (local with offset or UTC Z). Omit for ASAP.",
    ),
    require_approval: bool = typer.Option(False, "--require-approval"),
) -> None:
    """Add a post job to the queue."""
    cfg, store = _load()
    acct = cfg.get_account(account)
    sched = None
    if at:
        sched = datetime.fromisoformat(at.replace("Z", "+00:00"))
        if sched.tzinfo is None:
            sched = sched.replace(tzinfo=timezone.utc)
    approved = not (require_approval or cfg.require_post_approval)
    job = store.add_post_job(
        acct.id,
        text,
        scheduled_at=sched,
        approved=approved,
        state="awaiting_approval" if not approved else "pending",
    )
    typer.echo(f"queued job {job.id} approved={approved}")


@app.command()
def growth_enqueue(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
) -> None:
    """Enqueue one growth template if limits allow."""
    cfg, store = _load()
    msg = enqueue_growth_if_allowed(cfg, store, account)
    typer.echo(msg)


@app.command("timeline-scan")
def timeline_scan_cmd(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
) -> None:
    """Scroll home timeline and save high-engagement candidates (best-effort)."""
    cfg, store = _load()
    set_worker(store, "scan", "running", "timeline-scan")
    try:
        stats = scan_timeline(cfg, store, account_id=account)
        typer.echo(stats)
    finally:
        set_worker(store, "scan", "idle", "")


@app.command()
def dry_run(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
) -> None:
    """Dry-run the next due job (no submit)."""
    cfg, store = _load()
    msg = dry_run_next(cfg, store, account_id=account)
    typer.echo(msg)


@app.command()
def dashboard(
    host: Optional[str] = typer.Option(None, "--host"),
    port: Optional[int] = typer.Option(None, "--port"),
) -> None:
    """Start local web dashboard (default 127.0.0.1)."""
    cfg = load_config(_cfg_path())
    data = cfg.resolve_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    token = ensure_dashboard_token(cfg, data)
    h = host or cfg.dashboard.host
    p = port or cfg.dashboard.port
    if h in ("0.0.0.0", "::"):
        typer.echo(
            "WARNING: binding to all interfaces; use only on trusted networks.",
            err=True,
        )
    typer.echo(f"Dashboard token (use ?token=... ): {token}")
    typer.echo(f"Open http://{h}:{p}/?token={token}")
    os.environ["X_AUTOPOSTER_CONFIG_PATH"] = str(_cfg_path().resolve())
    uvicorn.run(
        "x_autoposter.web:app",
        host=h,
        port=p,
        factory=False,
        log_level="info",
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
