from __future__ import annotations

import hashlib
import random
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from x_autoposter.config import AppConfig
from x_autoposter.metrics_parse import parse_count
from x_autoposter.store import EngagementCandidate, Store


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def launch_context(
    p: Playwright, cfg: AppConfig, account_id: str | None = None
) -> tuple[BrowserContext, Path]:
    acct = cfg.get_account(account_id)
    user_data = Path(acct.user_data_dir).expanduser().resolve()
    user_data.mkdir(parents=True, exist_ok=True)
    browser = p.chromium.launch_persistent_context(
        user_data_dir=str(user_data),
        headless=cfg.playwright.headless,
        channel=None,
        args=["--disable-blink-features=AutomationControlled"],
    )
    browser.set_default_timeout(cfg.playwright.timeout_ms)
    return browser, user_data


def open_login(cfg: AppConfig, account_id: str | None = None) -> None:
    with sync_playwright() as p:
        ctx, _ = launch_context(p, cfg, account_id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://x.com/login", wait_until="domcontentloaded")
            page.pause()
        finally:
            ctx.close()


def post_text(
    cfg: AppConfig,
    store: Store,
    body: str,
    *,
    account_id: str | None = None,
    dry_run: bool = False,
    media_paths: list[str] | None = None,
) -> str:
    acct = cfg.get_account(account_id)
    if dry_run:
        store.log("INFO", f"[dry-run] would post ({len(body)} chars)", account_id=acct.id)
        return "dry-run: skipped"

    with sync_playwright() as p:
        ctx, _ = launch_context(p, cfg, acct.id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://x.com/home", wait_until="domcontentloaded")
            time.sleep(1 + random.random())
            compose = page.get_by_role("textbox", name=re.compile("Post|ポスト|いま|What", re.I))
            if not compose.count():
                compose = page.locator('[data-testid="tweetTextarea_0"]').first
            compose.click(timeout=15000)
            compose.fill(body, timeout=15000)
            if media_paths:
                file_input = page.locator('input[type="file"]')
                mp = [str(Path(x).expanduser().resolve()) for x in media_paths]
                file_input.first.set_input_files(mp)
                time.sleep(2)
            btn = page.get_by_role("button", name=re.compile("^Post$|^ポスト$", re.I))
            btn.click(timeout=15000)
            time.sleep(3)
            store.log("INFO", "Posted via composer", account_id=acct.id, context={"chars": len(body)})
            return "ok"
        except Exception as e:
            store.log("ERROR", str(e), account_id=acct.id)
            raise
        finally:
            ctx.close()


def _article_promoted(article_html: str, text: str) -> bool:
    low = (article_html + text).lower()
    return any(
        x in low
        for x in (
            "promoted",
            "プロモーション",
            "広告",
            "ad by",
            "sponsored",
        )
    )


def _extract_from_article(
    page: Page,
    article,
    scroll_depth: int,
    feed_kind: str,
    *,
    exclude_promoted: bool,
) -> EngagementCandidate | None:
    try:
        html = article.inner_html(timeout=2000)
        text_el = article.locator('[data-testid="tweetText"]').first
        body = ""
        if text_el.count():
            body = text_el.inner_text(timeout=2000)[:500]
        if exclude_promoted and _article_promoted(html, body):
            return None

        link = article.locator('a[href*="/status/"]').first
        href = link.get_attribute("href") if link.count() else None
        permalink = urljoin("https://x.com", href) if href else None

        user_link = article.locator('a[href^="/"]').filter(has_text=re.compile(r"^@")).first
        handle = None
        if user_link.count():
            h = user_link.get_attribute("href")
            if h and h.startswith("/") and "/status/" not in h:
                handle = h.strip("/").split("/")[0]

        def metric_from_aria(testid: str) -> int | None:
            btn = article.locator(f'[data-testid="{testid}"]').first
            if not btn.count():
                return None
            label = btn.get_attribute("aria-label") or ""
            m = re.search(r"([\d,.]+[KkMm万]?|[\d,]+)\s*", label.replace(",", ""))
            if m:
                return parse_count(m.group(1))
            nums = re.findall(r"\d[\d,]*", label)
            if nums:
                return parse_count(nums[-1])
            return None

        likes = metric_from_aria("like")
        reposts = metric_from_aria("retweet") or metric_from_aria("unretweet")
        replies = metric_from_aria("reply")

        dedupe = permalink or hashlib.sha256(f"{handle}:{body}".encode()).hexdigest()[:24]

        w_like, w_rp = 1.0, 2.0
        score = None
        if likes is not None or reposts is not None:
            score = w_like * (likes or 0) + w_rp * (reposts or 0)

        return EngagementCandidate(
            id=str(uuid.uuid4()),
            permalink=permalink,
            author_handle=handle,
            body_preview=body,
            likes=likes,
            reposts=reposts,
            replies=replies,
            feed_kind=feed_kind,
            scroll_depth=scroll_depth,
            dedupe_key=dedupe,
            score=score,
            fetched_at=_utc_now(),
            raw_json=None,
        )
    except Exception:
        return None


def scan_timeline(
    cfg: AppConfig,
    store: Store,
    *,
    account_id: str | None = None,
    progress_callback: Any | None = None,
) -> dict[str, int]:
    tcfg = cfg.timeline_scan
    acct = cfg.get_account(account_id)
    feed_kind = "home" if "home" in tcfg.feed_url else "custom"
    collected: list[EngagementCandidate] = []
    seen: set[str] = set()

    with sync_playwright() as p:
        ctx, _ = launch_context(p, cfg, acct.id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(tcfg.feed_url, wait_until="domcontentloaded")
            time.sleep(2)

            for depth in range(tcfg.max_scrolls):
                if len(collected) >= tcfg.max_items:
                    break
                articles = page.locator(tcfg.article_selector).all()
                for art in articles:
                    if len(collected) >= tcfg.max_items:
                        break
                    cand = _extract_from_article(
                        page, art, depth, feed_kind, exclude_promoted=tcfg.exclude_promoted
                    )
                    if not cand:
                        continue
                    if tcfg.exclude_promoted is False:
                        pass
                    if cand.dedupe_key in seen:
                        continue
                    seen.add(cand.dedupe_key)
                    collected.append(cand)

                pause = (tcfg.scroll_pause_ms + random.randint(0, tcfg.scroll_jitter_ms)) / 1000
                page.mouse.wheel(0, 2000)
                time.sleep(pause)
                if progress_callback:
                    progress_callback(depth + 1, len(collected))

            inserted = store.upsert_candidates(collected)
            store.log(
                "INFO",
                f"timeline scan: scrolls={tcfg.max_scrolls}, unique={len(collected)}, new_rows={inserted}",
                account_id=acct.id,
            )
            return {"collected": len(collected), "inserted": inserted}
        finally:
            ctx.close()
