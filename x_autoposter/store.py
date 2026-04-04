from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from filelock import FileLock


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass
class PostJob:
    id: str
    account_id: str
    body: str
    media_paths: list[str]
    scheduled_at: datetime | None
    state: str
    dry_run: bool
    approved: bool
    approved_at: datetime | None
    result_message: str | None
    created_at: datetime
    updated_at: datetime
    priority: int = 0
    attempt_count: int = 0
    quoted_tweet_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "account_id": self.account_id,
            "body": self.body,
            "media_paths": self.media_paths,
            "scheduled_at": _iso(self.scheduled_at),
            "state": self.state,
            "dry_run": self.dry_run,
            "approved": self.approved,
            "approved_at": _iso(self.approved_at),
            "result_message": self.result_message,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "priority": self.priority,
            "attempt_count": self.attempt_count,
            "quoted_tweet_url": self.quoted_tweet_url,
        }


@dataclass
class EngagementCandidate:
    id: str
    permalink: str | None
    author_handle: str | None
    body_preview: str
    likes: int | None
    reposts: int | None
    replies: int | None
    feed_kind: str
    scroll_depth: int
    dedupe_key: str
    score: float | None
    fetched_at: datetime
    raw_json: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "permalink": self.permalink,
            "author_handle": self.author_handle,
            "body_preview": self.body_preview,
            "likes": self.likes,
            "reposts": self.reposts,
            "replies": self.replies,
            "feed_kind": self.feed_kind,
            "scroll_depth": self.scroll_depth,
            "dedupe_key": self.dedupe_key,
            "score": self.score,
            "fetched_at": _iso(self.fetched_at),
        }


@dataclass
class DraftFromCandidate:
    id: str
    candidate_id: str
    body: str
    state: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "candidate_id": self.candidate_id,
            "body": self.body,
            "state": self.state,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


@dataclass
class LogEntry:
    id: str
    ts: datetime
    level: str
    account_id: str | None
    message: str
    context_json: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ts": _iso(self.ts),
            "level": self.level,
            "account_id": self.account_id,
            "message": self.message,
            "context": json.loads(self.context_json) if self.context_json else None,
        }


class Store:
    """SQLite persistence with a file lock for CLI + dashboard concurrency."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "autoposter.db"
        self.lock_path = self.data_dir / "autoposter.lock"
        self._local = threading.local()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=60,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        if not hasattr(self._local, "conn"):
            self._local.conn = self._connect()
            self._local.depth = 0
        self._local.depth += 1
        try:
            yield self._local.conn
        finally:
            self._local.depth -= 1
            if self._local.depth == 0:
                self._local.conn.close()
                delattr(self._local, "conn")

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Serialize writers across processes (CLI + dashboard)."""
        with FileLock(str(self.lock_path), timeout=120):
            yield

    def init_db(self) -> None:
        with self.lock():
            with self._conn() as conn:
                conn.executescript(
                    """
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS meta (
                      k TEXT PRIMARY KEY,
                      v TEXT
                    );
                    CREATE TABLE IF NOT EXISTS post_jobs (
                      id TEXT PRIMARY KEY,
                      account_id TEXT NOT NULL,
                      body TEXT NOT NULL,
                      media_paths TEXT NOT NULL,
                      scheduled_at TEXT,
                      state TEXT NOT NULL,
                      dry_run INTEGER NOT NULL DEFAULT 0,
                      approved INTEGER NOT NULL DEFAULT 1,
                      approved_at TEXT,
                      result_message TEXT,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      priority INTEGER NOT NULL DEFAULT 0,
                      attempt_count INTEGER NOT NULL DEFAULT 0,
                      quoted_tweet_url TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_jobs_state_sched
                      ON post_jobs(state, scheduled_at, priority);
                    CREATE TABLE IF NOT EXISTS engagement_candidates (
                      id TEXT PRIMARY KEY,
                      permalink TEXT,
                      author_handle TEXT,
                      body_preview TEXT NOT NULL,
                      likes INTEGER,
                      reposts INTEGER,
                      replies INTEGER,
                      feed_kind TEXT NOT NULL,
                      scroll_depth INTEGER NOT NULL,
                      dedupe_key TEXT NOT NULL UNIQUE,
                      score REAL,
                      fetched_at TEXT NOT NULL,
                      raw_json TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_eng_score ON engagement_candidates(score);
                    CREATE TABLE IF NOT EXISTS drafts (
                      id TEXT PRIMARY KEY,
                      candidate_id TEXT NOT NULL,
                      body TEXT NOT NULL,
                      state TEXT NOT NULL,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      FOREIGN KEY(candidate_id) REFERENCES engagement_candidates(id)
                    );
                    CREATE TABLE IF NOT EXISTS logs (
                      id TEXT PRIMARY KEY,
                      ts TEXT NOT NULL,
                      level TEXT NOT NULL,
                      account_id TEXT,
                      message TEXT NOT NULL,
                      context_json TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts);
                    CREATE TABLE IF NOT EXISTS growth_state (
                      account_id TEXT PRIMARY KEY,
                      last_post_at TEXT,
                      posts_today_date TEXT,
                      posts_today_count INTEGER NOT NULL DEFAULT 0,
                      template_index INTEGER NOT NULL DEFAULT 0
                    );
                    """
                )
                self._migrate_post_jobs_columns(conn)

    def _migrate_post_jobs_columns(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute("PRAGMA table_info(post_jobs)").fetchall()
        names = {r[1] for r in rows}
        if "attempt_count" not in names:
            conn.execute(
                "ALTER TABLE post_jobs ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0"
            )
        if "quoted_tweet_url" not in names:
            conn.execute("ALTER TABLE post_jobs ADD COLUMN quoted_tweet_url TEXT")

    def get_meta(self, key: str) -> str | None:
        with self.lock():
            with self._conn() as conn:
                row = conn.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
                return row["v"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                    (key, value),
                )

    def is_growth_template_disabled_override(self, template_id: str) -> bool:
        v = self.get_meta(f"growth_tpl_disabled:{template_id}")
        return v == "1"

    def set_growth_template_disabled(self, template_id: str, disabled: bool) -> None:
        self.set_meta(f"growth_tpl_disabled:{template_id}", "1" if disabled else "0")

    def log(
        self,
        level: str,
        message: str,
        account_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        eid = str(uuid.uuid4())
        ctx = json.dumps(context, ensure_ascii=False) if context else None
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO logs(id,ts,level,account_id,message,context_json) VALUES(?,?,?,?,?,?)",
                    (eid, _iso(_utc_now()), level, account_id, message, ctx),
                )

    def list_logs(
        self,
        limit: int = 200,
        level: str | None = None,
        account_id: str | None = None,
        q: str | None = None,
    ) -> list[LogEntry]:
        with self.lock():
            with self._conn() as conn:
                sql = "SELECT * FROM logs WHERE 1=1"
                params: list[Any] = []
                if level:
                    sql += " AND level = ?"
                    params.append(level)
                if account_id:
                    sql += " AND account_id = ?"
                    params.append(account_id)
                if q:
                    sql += " AND message LIKE ?"
                    params.append(f"%{q}%")
                sql += " ORDER BY ts DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [
                    LogEntry(
                        id=r["id"],
                        ts=_parse_iso(r["ts"]) or _utc_now(),
                        level=r["level"],
                        account_id=r["account_id"],
                        message=r["message"],
                        context_json=r["context_json"],
                    )
                    for r in rows
                ]

    def add_post_job(
        self,
        account_id: str,
        body: str,
        *,
        media_paths: list[str] | None = None,
        scheduled_at: datetime | None = None,
        dry_run: bool = False,
        approved: bool = True,
        state: str | None = None,
        priority: int = 0,
        quoted_tweet_url: str | None = None,
    ) -> PostJob:
        jid = str(uuid.uuid4())
        now = _utc_now()
        st = state or ("pending" if approved else "awaiting_approval")
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO post_jobs(
                      id, account_id, body, media_paths, scheduled_at, state, dry_run,
                      approved, approved_at, result_message, created_at, updated_at, priority,
                      attempt_count, quoted_tweet_url
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        jid,
                        account_id,
                        body,
                        json.dumps(media_paths or []),
                        _iso(scheduled_at),
                        st,
                        int(dry_run),
                        int(approved),
                        _iso(now) if approved else None,
                        None,
                        _iso(now),
                        _iso(now),
                        priority,
                        0,
                        quoted_tweet_url,
                    ),
                )
        return self.get_post_job(jid)  # type: ignore[return-value]

    def get_post_job(self, job_id: str) -> PostJob | None:
        with self.lock():
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM post_jobs WHERE id = ?", (job_id,)).fetchone()
                return self._row_job(row) if row else None

    def _row_job(self, r: sqlite3.Row) -> PostJob:
        keys = r.keys()
        return PostJob(
            id=r["id"],
            account_id=r["account_id"],
            body=r["body"],
            media_paths=json.loads(r["media_paths"] or "[]"),
            scheduled_at=_parse_iso(r["scheduled_at"]),
            state=r["state"],
            dry_run=bool(r["dry_run"]),
            approved=bool(r["approved"]),
            approved_at=_parse_iso(r["approved_at"]),
            result_message=r["result_message"],
            created_at=_parse_iso(r["created_at"]) or _utc_now(),
            updated_at=_parse_iso(r["updated_at"]) or _utc_now(),
            priority=r["priority"],
            attempt_count=r["attempt_count"] if "attempt_count" in keys else 0,
            quoted_tweet_url=r["quoted_tweet_url"] if "quoted_tweet_url" in keys else None,
        )

    def list_recent_bodies(self, account_id: str, limit: int = 20) -> list[str]:
        with self.lock():
            with self._conn() as conn:
                rows = conn.execute(
                    """
                    SELECT body FROM post_jobs
                    WHERE account_id = ? AND state IN ('done','pending','running','awaiting_approval')
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (account_id, limit),
                ).fetchall()
        return [r["body"] for r in rows]

    def list_post_jobs(
        self,
        *,
        state: str | None = None,
        account_id: str | None = None,
        limit: int = 500,
    ) -> list[PostJob]:
        with self.lock():
            with self._conn() as conn:
                sql = "SELECT * FROM post_jobs WHERE 1=1"
                params: list[Any] = []
                if state:
                    sql += " AND state = ?"
                    params.append(state)
                if account_id:
                    sql += " AND account_id = ?"
                    params.append(account_id)
                sql += " ORDER BY COALESCE(scheduled_at, created_at) ASC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [self._row_job(r) for r in rows]

    def update_post_job(
        self,
        job_id: str,
        *,
        state: str | None = None,
        scheduled_at: datetime | None = None,
        result_message: str | None = None,
        body: str | None = None,
        approved: bool | None = None,
        priority: int | None = None,
        attempt_count: int | None = None,
        quoted_tweet_url: str | None = None,
    ) -> None:
        fields: list[str] = []
        vals: list[Any] = []
        if state is not None:
            fields.append("state = ?")
            vals.append(state)
        if scheduled_at is not None:
            fields.append("scheduled_at = ?")
            vals.append(_iso(scheduled_at))
        if result_message is not None:
            fields.append("result_message = ?")
            vals.append(result_message)
        if body is not None:
            fields.append("body = ?")
            vals.append(body)
        if approved is not None:
            fields.append("approved = ?")
            vals.append(int(approved))
            if approved:
                fields.append("approved_at = ?")
                vals.append(_iso(_utc_now()))
        if priority is not None:
            fields.append("priority = ?")
            vals.append(priority)
        if attempt_count is not None:
            fields.append("attempt_count = ?")
            vals.append(attempt_count)
        if quoted_tweet_url is not None:
            fields.append("quoted_tweet_url = ?")
            vals.append(quoted_tweet_url)
        if not fields:
            return
        fields.append("updated_at = ?")
        vals.append(_iso(_utc_now()))
        vals.append(job_id)
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    f"UPDATE post_jobs SET {', '.join(fields)} WHERE id = ?",
                    vals,
                )

    def approve_post_job(self, job_id: str) -> None:
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    """
                    UPDATE post_jobs
                    SET approved = 1, approved_at = ?, state = CASE
                      WHEN state = 'awaiting_approval' THEN 'pending'
                      ELSE state END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (_iso(_utc_now()), _iso(_utc_now()), job_id),
                )

    def count_jobs_today(self, tz: timezone | None = None) -> tuple[int, int]:
        """Returns (scheduled_for_today, completed_today)."""
        tz = tz or timezone(timedelta(hours=9))
        today = datetime.now(tz).date()

        def is_today(dt: datetime | None) -> bool:
            if not dt:
                return False
            return dt.astimezone(tz).date() == today

        with self.lock():
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT scheduled_at, state, updated_at FROM post_jobs"
                ).fetchall()
        sched = 0
        done = 0
        for r in rows:
            sa = _parse_iso(r["scheduled_at"])
            if r["state"] in ("pending", "running") and is_today(sa):
                sched += 1
            if r["state"] == "done" and is_today(_parse_iso(r["updated_at"])):
                done += 1
        return sched, done

    def upsert_candidates(self, items: list[EngagementCandidate]) -> int:
        inserted = 0
        with self.lock():
            with self._conn() as conn:
                for it in items:
                    try:
                        conn.execute(
                            """
                            INSERT INTO engagement_candidates(
                              id, permalink, author_handle, body_preview, likes, reposts, replies,
                              feed_kind, scroll_depth, dedupe_key, score, fetched_at, raw_json
                            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                it.id,
                                it.permalink,
                                it.author_handle,
                                it.body_preview,
                                it.likes,
                                it.reposts,
                                it.replies,
                                it.feed_kind,
                                it.scroll_depth,
                                it.dedupe_key,
                                it.score,
                                _iso(it.fetched_at),
                                it.raw_json,
                            ),
                        )
                        inserted += 1
                    except sqlite3.IntegrityError:
                        pass
        return inserted

    def list_candidates(self, limit: int = 200) -> list[EngagementCandidate]:
        with self.lock():
            with self._conn() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM engagement_candidates
                    ORDER BY (score IS NULL), score DESC, fetched_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [self._row_cand(r) for r in rows]

    def _row_cand(self, r: sqlite3.Row) -> EngagementCandidate:
        return EngagementCandidate(
            id=r["id"],
            permalink=r["permalink"],
            author_handle=r["author_handle"],
            body_preview=r["body_preview"],
            likes=r["likes"],
            reposts=r["reposts"],
            replies=r["replies"],
            feed_kind=r["feed_kind"],
            scroll_depth=r["scroll_depth"],
            dedupe_key=r["dedupe_key"],
            score=r["score"],
            fetched_at=_parse_iso(r["fetched_at"]) or _utc_now(),
            raw_json=r["raw_json"],
        )

    def add_draft(self, candidate_id: str, body: str) -> DraftFromCandidate:
        did = str(uuid.uuid4())
        now = _utc_now()
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO drafts(id, candidate_id, body, state, created_at, updated_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (did, candidate_id, body, "draft", _iso(now), _iso(now)),
                )
        return self.get_draft(did)  # type: ignore[return-value]

    def get_draft(self, draft_id: str) -> DraftFromCandidate | None:
        with self.lock():
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
                if not row:
                    return None
                return DraftFromCandidate(
                    id=row["id"],
                    candidate_id=row["candidate_id"],
                    body=row["body"],
                    state=row["state"],
                    created_at=_parse_iso(row["created_at"]) or _utc_now(),
                    updated_at=_parse_iso(row["updated_at"]) or _utc_now(),
                )

    def list_drafts(self, limit: int = 100) -> list[DraftFromCandidate]:
        with self.lock():
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM drafts ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
                return [
                    DraftFromCandidate(
                        id=r["id"],
                        candidate_id=r["candidate_id"],
                        body=r["body"],
                        state=r["state"],
                        created_at=_parse_iso(r["created_at"]) or _utc_now(),
                        updated_at=_parse_iso(r["updated_at"]) or _utc_now(),
                    )
                    for r in rows
                ]

    def update_draft(self, draft_id: str, body: str | None = None, state: str | None = None) -> None:
        fields = ["updated_at = ?"]
        vals: list[Any] = [_iso(_utc_now())]
        if body is not None:
            fields.append("body = ?")
            vals.append(body)
        if state is not None:
            fields.append("state = ?")
            vals.append(state)
        vals.append(draft_id)
        with self.lock():
            with self._conn() as conn:
                conn.execute(f"UPDATE drafts SET {', '.join(fields)} WHERE id = ?", vals)

    def get_growth_state(self, account_id: str) -> dict[str, Any]:
        with self.lock():
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM growth_state WHERE account_id = ?", (account_id,)
                ).fetchone()
        if not row:
            return {
                "last_post_at": None,
                "posts_today_date": None,
                "posts_today_count": 0,
                "template_index": 0,
            }
        return {
            "last_post_at": row["last_post_at"],
            "posts_today_date": row["posts_today_date"],
            "posts_today_count": row["posts_today_count"],
            "template_index": row["template_index"],
        }

    def update_growth_state(
        self,
        account_id: str,
        *,
        last_post_at: datetime | None = None,
        posts_today_date: str | None = None,
        posts_today_count: int | None = None,
        template_index: int | None = None,
    ) -> None:
        with self.lock():
            with self._conn() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO growth_state(account_id) VALUES (?)",
                    (account_id,),
                )
                cur = conn.execute("SELECT * FROM growth_state WHERE account_id = ?", (account_id,))
                row = cur.fetchone()
                lp = _iso(last_post_at) if last_post_at else row["last_post_at"]
                ptd = posts_today_date if posts_today_date is not None else row["posts_today_date"]
                ptc = (
                    posts_today_count
                    if posts_today_count is not None
                    else row["posts_today_count"]
                )
                ti = template_index if template_index is not None else row["template_index"]
                conn.execute(
                    """
                    UPDATE growth_state
                    SET last_post_at = ?, posts_today_date = ?, posts_today_count = ?, template_index = ?
                    WHERE account_id = ?
                    """,
                    (lp, ptd, ptc, ti, account_id),
                )


def count_posts_today_for_account(store: Store, account_id: str, tz_hours: int = 9) -> int:
    tz = timezone(timedelta(hours=tz_hours))
    today = datetime.now(tz).date().isoformat()
    st = store.get_growth_state(account_id)
    if st.get("posts_today_date") == today:
        return int(st.get("posts_today_count") or 0)
    return 0


def bump_growth_post(store: Store, account_id: str, tz_hours: int = 9) -> None:
    tz = timezone(timedelta(hours=tz_hours))
    today = datetime.now(tz).date().isoformat()
    st = store.get_growth_state(account_id)
    count = 0
    if st.get("posts_today_date") == today:
        count = int(st.get("posts_today_count") or 0)
    store.update_growth_state(
        account_id,
        last_post_at=_utc_now(),
        posts_today_date=today,
        posts_today_count=count + 1,
    )
