from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from x_autoposter.config import AppConfig
from x_autoposter.playwright_ops import post_text
from x_autoposter.store import Store


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _count_completed_today(store: Store, account_id: str, tz_hours: int = 9) -> int:
    tz = timezone(timedelta(hours=tz_hours))
    today = datetime.now(tz).date()
    with store.lock():
        with store._conn() as conn:  # noqa: SLF001
            rows = conn.execute(
                "SELECT updated_at FROM post_jobs WHERE account_id = ? AND state = 'done'",
                (account_id,),
            ).fetchall()
    n = 0
    for r in rows:
        ts = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts.astimezone(tz).date() == today:
            n += 1
    return n


def _last_post_time(store: Store, account_id: str) -> datetime | None:
    raw = store.get_meta(f"last_post_at:{account_id}")
    if not raw:
        return None
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def _set_last_post_time(store: Store, account_id: str, ts: datetime) -> None:
    store.set_meta(f"last_post_at:{account_id}", ts.astimezone(timezone.utc).isoformat())


def pick_next_job(store: Store, account_id: str | None) -> Any:
    now = _utc_now()
    jobs = store.list_post_jobs(limit=500)
    candidates = []
    for j in jobs:
        if j.state != "pending":
            continue
        if not j.approved:
            continue
        if account_id and j.account_id != account_id:
            continue
        if j.scheduled_at and j.scheduled_at > now:
            continue
        candidates.append(j)
    if not candidates:
        return None
    candidates.sort(
        key=lambda x: (
            -x.priority,
            x.scheduled_at or x.created_at,
            x.created_at,
        )
    )
    return candidates[0]


def run_next_due(
    cfg: AppConfig,
    store: Store,
    *,
    account_id: str | None = None,
    dry_run: bool = False,
) -> str:
    job = pick_next_job(store, account_id)
    if not job:
        return "no pending jobs"

    acct_id = job.account_id
    if _count_completed_today(store, acct_id) >= cfg.rate.max_posts_per_day:
        return "rate: max_posts_per_day reached"

    last = _last_post_time(store, acct_id)
    if last:
        wait = cfg.rate.min_interval_seconds + random.randint(0, cfg.rate.jitter_seconds)
        if (_utc_now() - last).total_seconds() < wait:
            return f"rate: min_interval not elapsed ({wait}s)"

    store.update_post_job(job.id, state="running")
    try:
        msg = post_text(
            cfg,
            store,
            job.body,
            account_id=acct_id,
            dry_run=dry_run or job.dry_run,
            media_paths=job.media_paths,
        )
        store.update_post_job(job.id, state="done", result_message=msg)
        _set_last_post_time(store, acct_id, _utc_now())
        if job.body.strip() in _growth_template_bodies(cfg):
            from x_autoposter.store import bump_growth_post

            bump_growth_post(store, acct_id)
            store.set_meta(f"growth_last_done:{acct_id}", _utc_now().isoformat())
        store.log("INFO", f"job {job.id} done: {msg}", account_id=acct_id)
        return msg
    except Exception as e:
        store.update_post_job(job.id, state="failed", result_message=str(e))
        store.log("ERROR", f"job {job.id} failed: {e}", account_id=acct_id)
        raise


def dry_run_next(cfg: AppConfig, store: Store, *, account_id: str | None = None) -> str:
    job = pick_next_job(store, account_id)
    if not job:
        return "no pending jobs"
    return post_text(
        cfg,
        store,
        job.body,
        account_id=job.account_id,
        dry_run=True,
        media_paths=job.media_paths,
    )


def _growth_template_bodies(cfg: AppConfig) -> set[str]:
    return {t.text.strip() for t in cfg.growth.templates if t.enabled}


def _growth_posts_completed_today(store: Store, cfg: AppConfig, account_id: str) -> int:
    bodies = _growth_template_bodies(cfg)
    if not bodies:
        return 0
    tz = timezone(timedelta(hours=9))
    today = datetime.now(tz).date()
    with store.lock():
        with store._conn() as conn:  # noqa: SLF001
            rows = conn.execute(
                """
                SELECT body, updated_at FROM post_jobs
                WHERE account_id = ? AND state = 'done'
                """,
                (account_id,),
            ).fetchall()
    n = 0
    for r in rows:
        if r["body"].strip() not in bodies:
            continue
        ts = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts.astimezone(tz).date() == today:
            n += 1
    return n


def enqueue_growth_if_allowed(cfg: AppConfig, store: Store, account_id: str | None = None) -> str:
    acct = cfg.get_account(account_id)
    g = cfg.growth
    enabled = [t for t in g.templates if t.enabled]
    if not enabled:
        return "no growth templates enabled"

    if _growth_posts_completed_today(store, cfg, acct.id) >= g.max_per_day:
        return "growth: max_per_day reached"

    last_raw = store.get_meta(f"growth_last_done:{acct.id}")
    if last_raw:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if (_utc_now() - last).total_seconds() < g.min_interval_minutes * 60:
            return "growth: min_interval not elapsed"

    idx = int(st.get("template_index") or 0)
    if g.rotation == "random":
        tmpl = random.choice(enabled)
    else:
        tmpl = enabled[idx % len(enabled)]
        store.update_growth_state(acct.id, template_index=(idx + 1) % len(enabled))

    require = cfg.require_post_approval
    store.add_post_job(
        acct.id,
        tmpl.text,
        approved=not require,
        state="awaiting_approval" if require else "pending",
    )
    store.log("INFO", f"growth template enqueued: {tmpl.id}", account_id=acct.id)
    return f"enqueued growth: {tmpl.id}"
