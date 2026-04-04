from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
import uvicorn

from x_autoposter.config import EnvSettings, load_config
from x_autoposter.dashboard_auth import ensure_dashboard_token
from x_autoposter.netutil import format_dashboard_urls
from x_autoposter.playwright_ops import open_login, scan_timeline
from x_autoposter.scheduler import (
    dry_run_next,
    enqueue_growth_if_allowed,
    run_next_due,
)
from x_autoposter.store import Store
from x_autoposter.template_render import render_post_body_for_config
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


def _set_growth_phase(on: bool) -> None:
    p = _cfg_path()
    import yaml

    with p.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    raw["growth_phase"] = on
    with p.open("w", encoding="utf-8") as f:
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)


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
    media: Optional[str] = typer.Option(
        None,
        "--media",
        "-m",
        help="Comma-separated image/video paths",
    ),
    quote: Optional[str] = typer.Option(
        None,
        "--quote",
        help="Tweet URL to open for Quote flow (optional)",
    ),
    priority: int = typer.Option(0, "--priority", "-p"),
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
    paths = [x.strip() for x in media.split(",") if x.strip()] if media else None
    job = store.add_post_job(
        acct.id,
        text,
        media_paths=paths,
        scheduled_at=sched,
        approved=approved,
        state="awaiting_approval" if not approved else "pending",
        priority=priority,
        quoted_tweet_url=quote,
    )
    typer.echo(f"queued job {job.id} approved={approved}")


@app.command()
def growth_enqueue(
    account: Optional[str] = typer.Option(None, "--account", "-a"),
    force: bool = typer.Option(
        False,
        "--force",
        help="Enqueue even when growth_phase is false in config",
    ),
) -> None:
    """Enqueue one growth template if limits allow."""
    cfg, store = _load()
    if not cfg.growth_phase and not force:
        typer.echo("growth_phase is false; use --force or growth-phase --on")
        raise typer.Exit(1)
    msg = enqueue_growth_if_allowed(cfg, store, account)
    typer.echo(msg)


@app.command("growth-phase")
def growth_phase_cmd(
    on: Optional[bool] = typer.Option(None, "--on"),
    off: Optional[bool] = typer.Option(None, "--off"),
) -> None:
    """Toggle growth_phase flag in config.yaml."""
    if on and off:
        typer.echo("use either --on or --off", err=True)
        raise typer.Exit(1)
    if on:
        _set_growth_phase(True)
        typer.echo("growth_phase = true")
    elif off:
        _set_growth_phase(False)
        typer.echo("growth_phase = false")
    else:
        cfg, _ = _load()
        typer.echo(f"growth_phase = {cfg.growth_phase}")


@app.command("approve-draft")
def approve_draft_cmd(
    draft_id: str = typer.Argument(...),
    account: Optional[str] = typer.Option(None, "--account", "-a"),
) -> None:
    """Approve a draft and enqueue as pending post job."""
    cfg, store = _load()
    d = store.get_draft(draft_id)
    if not d:
        typer.echo("draft not found", err=True)
        raise typer.Exit(1)
    acct = cfg.get_account(account)
    store.update_draft(draft_id, state="approved")
    body = render_post_body_for_config(cfg, d.body)
    job = store.add_post_job(acct.id, body, approved=True, state="pending")
    typer.echo(f"approved -> job {job.id}")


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
    lan: bool = typer.Option(
        False,
        "--lan",
        help="Bind 0.0.0.0 so phones on the same Wi‑Fi can connect (still use token).",
    ),
) -> None:
    """Start local web dashboard (default 127.0.0.1). Use --lan or dashboard.bind_all_interfaces for phone."""
    cfg = load_config(_cfg_path())
    data = cfg.resolve_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    token = ensure_dashboard_token(cfg, data)
    if host is not None:
        h = host
    elif lan or cfg.dashboard.bind_all_interfaces:
        h = "0.0.0.0"
    else:
        h = cfg.dashboard.host
    p = port or cfg.dashboard.port
    if h in ("0.0.0.0", "::"):
        typer.echo(
            "WARNING: LAN から届きます。信頼できる Wi‑Fi のみで使い、トークンを共有しないでください。",
            err=True,
        )
    typer.echo(f"トークン（URL の ?token= ）: {token}")
    typer.echo("開く URL（スマホは同じ Wi‑Fi の PC IP を使う）:")
    for line in format_dashboard_urls(h, p, token, paths=["/", "/quick"]):
        typer.echo(f"  {line}")
    os.environ["X_AUTOPOSTER_CONFIG_PATH"] = str(_cfg_path().resolve())
    uvicorn.run(
        "x_autoposter.web:app",
        host=h,
        port=p,
        factory=False,
        log_level="info",
    )


@app.command()
def mobile(
    port: Optional[int] = typer.Option(None, "--port"),
) -> None:
    """Dashboard on this phone only (127.0.0.1). Use with Termux; open URL in Chrome on same device."""
    cfg = load_config(_cfg_path())
    data = cfg.resolve_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    token = ensure_dashboard_token(cfg, data)
    p = port or cfg.dashboard.port
    h = "127.0.0.1"
    typer.echo("スマホ単体モード: この端末のブラウザで次を開いてください。")
    typer.echo(f"トークン: {token}")
    quick = f"http://127.0.0.1:{p}/quick?token={token}"
    home = f"http://127.0.0.1:{p}/?token={token}"
    typer.echo(f"  クイック: {quick}")
    typer.echo(f"  ホーム:   {home}")
    if os.environ.get("TERMUX_VERSION"):
        typer.echo("")
        typer.echo("Termux からブラウザを開く例（トークンを置き換え）:")
        typer.echo(
            f'  am start -a android.intent.action.VIEW -d "{quick}"'
        )
    typer.echo("")
    typer.echo("詳細: docs/MOBILE_TERMUX.md（リポジトリ内）")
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
