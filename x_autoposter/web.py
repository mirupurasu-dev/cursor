from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from x_autoposter.config import load_config
from x_autoposter.dashboard_auth import ensure_dashboard_token
from x_autoposter.playwright_ops import scan_timeline
from x_autoposter.scheduler import (
    dry_run_next,
    enqueue_growth_if_allowed,
    run_next_due,
)
from x_autoposter.store import Store
from x_autoposter.worker_state import get_worker, set_worker

_PKG = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(_PKG / "templates"))


def _config_path() -> Path:
    raw = os.environ.get("X_AUTOPOSTER_CONFIG_PATH")
    return Path(raw).resolve() if raw else Path("config.yaml").resolve()


def get_app_context() -> tuple[Any, Store, str]:
    cfg = load_config(_config_path())
    data = cfg.resolve_data_dir()
    store = Store(data)
    store.init_db()
    token = ensure_dashboard_token(cfg, data)
    return cfg, store, token


app = FastAPI(title="X Autoposter Dashboard", docs_url=None, redoc_url=None)


def verify_token(
    request: Request,
    token: str | None = Query(None),
) -> None:
    cfg, store, expected = get_app_context()
    got = token or request.cookies.get("dashboard_token")
    if not got or got != expected:
        raise HTTPException(status_code=401, detail="invalid or missing token")


def verify_token_redirect(request: Request, token: str | None) -> str:
    _, _, expected = get_app_context()
    got = token or request.cookies.get("dashboard_token")
    if not got or got != expected:
        return ""
    return expected


@app.get("/", response_class=HTMLResponse)
def home(request: Request, token: str | None = Query(None)) -> Any:
    cfg, store, expected = get_app_context()
    if not token and not request.cookies.get("dashboard_token"):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": None},
        )
    if verify_token_redirect(request, token) != expected:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": "トークンが違います"},
        )
    tz = timezone(timedelta(hours=9))
    now = datetime.now(tz)
    jobs = store.list_post_jobs(limit=500)
    pending = [j for j in jobs if j.state == "pending" and j.approved]
    awaiting = [j for j in jobs if j.state == "awaiting_approval"]
    today = now.date()

    def is_today_sched(j) -> bool:
        if not j.scheduled_at:
            return False
        return j.scheduled_at.astimezone(tz).date() == today

    sched_today = sum(1 for j in jobs if is_today_sched(j) and j.state in ("pending", "running"))
    last24 = now - timedelta(hours=24)
    ok24 = 0
    fail24 = 0
    for j in jobs:
        if j.updated_at < last24.astimezone(timezone.utc):
            continue
        if j.state == "done":
            ok24 += 1
        elif j.state == "failed":
            fail24 += 1

    next_job = None
    for j in sorted(
        [x for x in jobs if x.state == "pending" and x.approved],
        key=lambda x: (x.scheduled_at or x.created_at, -x.priority),
    ):
        if j.scheduled_at and j.scheduled_at > datetime.now(timezone.utc):
            continue
        next_job = j
        break

    post_w = get_worker(store, "post")
    scan_w = get_worker(store, "scan")
    alerts: list[str] = []
    for j in jobs:
        if j.state == "failed" and j.updated_at > last24.astimezone(timezone.utc):
            alerts.append(f"失敗ジョブ: {j.id[:8]}… {j.result_message or ''}")

    acct = cfg.default_account()
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "request": request,
            "token": expected,
            "cfg": cfg,
            "sched_today": sched_today,
            "pending_count": len(pending),
            "awaiting_count": len(awaiting),
            "ok24": ok24,
            "fail24": fail24,
            "growth_phase": cfg.growth_phase,
            "active_account": acct.label or acct.id,
            "next_job": next_job,
            "post_worker": post_w,
            "scan_worker": scan_w,
            "alerts": alerts,
        },
    )


@app.post("/login")
def login_post(request: Request, token: str = Form(...)) -> Any:
    _, _, expected = get_app_context()
    if token.strip() != expected:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": "トークンが違います"},
            status_code=401,
        )
    r = RedirectResponse(url=f"/?token={expected}", status_code=303)
    r.set_cookie("dashboard_token", expected, httponly=True, max_age=86400 * 30, samesite="lax")
    return r


@app.get("/queue", response_class=HTMLResponse)
def queue_page(request: Request, token: str | None = Query(None)) -> Any:
    verify_token(request, token)
    _, store, expected = get_app_context()
    jobs = store.list_post_jobs(limit=500)
    return templates.TemplateResponse(
        request,
        "queue.html",
        {"request": request, "token": expected, "jobs": jobs},
    )


@app.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, token: str | None = Query(None)) -> Any:
    verify_token(request, token)
    _, store, expected = get_app_context()
    tz = timezone(timedelta(hours=9))
    jobs = [j for j in store.list_post_jobs(limit=500) if j.scheduled_at]
    by_day: dict[str, list] = defaultdict(list)
    for j in jobs:
        d = j.scheduled_at.astimezone(tz).strftime("%Y-%m-%d")
        by_day[d].append(j)
    return templates.TemplateResponse(
        request,
        "calendar.html",
        {"request": request, "token": expected, "by_day": dict(sorted(by_day.items()))},
    )


@app.get("/candidates", response_class=HTMLResponse)
def candidates_page(request: Request, token: str | None = Query(None)) -> Any:
    verify_token(request, token)
    _, store, expected = get_app_context()
    rows = store.list_candidates(300)
    return templates.TemplateResponse(
        request,
        "candidates.html",
        {"request": request, "token": expected, "rows": rows},
    )


@app.get("/drafts", response_class=HTMLResponse)
def drafts_page(request: Request, token: str | None = Query(None)) -> Any:
    verify_token(request, token)
    _, store, expected = get_app_context()
    rows = store.list_drafts(100)
    return templates.TemplateResponse(
        request,
        "drafts.html",
        {"request": request, "token": expected, "rows": rows},
    )


@app.get("/logs", response_class=HTMLResponse)
def logs_page(
    request: Request,
    token: str | None = Query(None),
    tail: str | None = Query(None),
) -> Any:
    verify_token(request, token)
    _, store, expected = get_app_context()
    rows = store.list_logs(300)
    return templates.TemplateResponse(
        request,
        "logs.html",
        {
            "request": request,
            "token": expected,
            "rows": rows,
            "auto_tail": tail == "1",
        },
    )


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, token: str | None = Query(None)) -> Any:
    verify_token(request, token)
    cfg, _, expected = get_app_context()
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "request": request,
            "token": expected,
            "cfg": cfg,
            "config_path": str(_config_path()),
            "data_dir": str(cfg.resolve_data_dir()),
        },
    )


class ActionOk(BaseModel):
    ok: bool
    message: str


@app.post("/api/run-once", response_model=ActionOk)
def api_run_once(request: Request, token: str | None = Query(None)) -> ActionOk:
    verify_token(request, token)
    cfg, store, _ = get_app_context()
    set_worker(store, "post", "running", "dashboard run-once")
    try:
        msg = run_next_due(cfg, store, dry_run=False)
        return ActionOk(ok=True, message=msg)
    except Exception as e:
        return ActionOk(ok=False, message=str(e))
    finally:
        set_worker(store, "post", "idle", "")


@app.post("/api/dry-run", response_model=ActionOk)
def api_dry_run(request: Request, token: str | None = Query(None)) -> ActionOk:
    verify_token(request, token)
    cfg, store, _ = get_app_context()
    try:
        msg = dry_run_next(cfg, store)
        return ActionOk(ok=True, message=msg)
    except Exception as e:
        return ActionOk(ok=False, message=str(e))


@app.post("/api/timeline-scan", response_model=ActionOk)
def api_timeline_scan(request: Request, token: str | None = Query(None)) -> ActionOk:
    verify_token(request, token)
    cfg, store, _ = get_app_context()
    set_worker(store, "scan", "running", "dashboard scan")

    def progress(scroll: int, n: int) -> None:
        set_worker(store, "scan", "running", f"scroll={scroll} items={n}")

    try:
        stats = scan_timeline(cfg, store, progress_callback=progress)
        return ActionOk(ok=True, message=str(stats))
    except Exception as e:
        return ActionOk(ok=False, message=str(e))
    finally:
        set_worker(store, "scan", "idle", "")


@app.post("/api/growth-enqueue", response_model=ActionOk)
def api_growth(request: Request, token: str | None = Query(None)) -> ActionOk:
    verify_token(request, token)
    cfg, store, _ = get_app_context()
    msg = enqueue_growth_if_allowed(cfg, store)
    return ActionOk(ok=True, message=msg)


@app.post("/api/queue/add")
def api_queue_add(
    request: Request,
    token: str | None = Query(None),
    body: str = Form(...),
    scheduled_at: str = Form(""),
) -> RedirectResponse:
    verify_token(request, token)
    cfg, store, expected = get_app_context()
    acct = cfg.default_account()
    sched = None
    if scheduled_at.strip():
        sched = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
        if sched.tzinfo is None:
            sched = sched.replace(tzinfo=timezone.utc)
    approved = not cfg.require_post_approval
    store.add_post_job(
        acct.id,
        body.strip(),
        scheduled_at=sched,
        approved=approved,
        state="awaiting_approval" if not approved else "pending",
    )
    return RedirectResponse(url=f"/queue?token={expected}", status_code=303)


@app.post("/api/job/cancel")
def api_job_cancel(
    request: Request,
    token: str | None = Query(None),
    job_id: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    store.update_post_job(job_id, state="cancelled")
    return RedirectResponse(url=f"/queue?token={expected}", status_code=303)


@app.post("/api/job/reschedule")
def api_job_reschedule(
    request: Request,
    token: str | None = Query(None),
    job_id: str = Form(...),
    scheduled_at: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    sched = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
    if sched.tzinfo is None:
        sched = sched.replace(tzinfo=timezone.utc)
    store.approve_post_job(job_id)
    store.update_post_job(job_id, scheduled_at=sched, state="pending")
    return RedirectResponse(url=f"/queue?token={expected}", status_code=303)


@app.post("/api/job/approve")
def api_job_approve(
    request: Request,
    token: str | None = Query(None),
    job_id: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    store.approve_post_job(job_id)
    return RedirectResponse(url=f"/queue?token={expected}", status_code=303)


@app.post("/api/draft/create")
def api_draft_create(
    request: Request,
    token: str | None = Query(None),
    candidate_id: str = Form(...),
    body: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    store.add_draft(candidate_id, body.strip())
    return RedirectResponse(url=f"/drafts?token={expected}", status_code=303)


@app.post("/api/draft/update")
def api_draft_update(
    request: Request,
    token: str | None = Query(None),
    draft_id: str = Form(...),
    body: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    store.update_draft(draft_id, body=body.strip())
    return RedirectResponse(url=f"/drafts?token={expected}", status_code=303)


@app.post("/api/draft/approve")
def api_draft_approve(
    request: Request,
    token: str | None = Query(None),
    draft_id: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    cfg, store, expected = get_app_context()
    d = store.get_draft(draft_id)
    if not d:
        raise HTTPException(404)
    acct = cfg.default_account()
    store.update_draft(draft_id, state="approved")
    store.add_post_job(acct.id, d.body, approved=True, state="pending")
    return RedirectResponse(url=f"/queue?token={expected}", status_code=303)


@app.post("/api/draft/reject")
def api_draft_reject(
    request: Request,
    token: str | None = Query(None),
    draft_id: str = Form(...),
) -> RedirectResponse:
    verify_token(request, token)
    _, store, expected = get_app_context()
    store.update_draft(draft_id, state="rejected")
    return RedirectResponse(url=f"/drafts?token={expected}", status_code=303)
