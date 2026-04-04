from __future__ import annotations

import os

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
from x_autoposter.human_playwright import (
    human_click_locator,
    human_focus_and_type,
    human_scroll_wheel,
)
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
    base_args = ["--disable-blink-features=AutomationControlled"]
    base_args.extend(cfg.playwright.extra_browser_args)
    exe = os.environ.get("X_AUTOPOSTER_CHROMIUM") or cfg.playwright.chromium_executable
    kw: dict[str, Any] = {
        "user_data_dir": str(user_data),
        "headless": cfg.playwright.headless,
        "channel": None,
        "args": base_args,
    }
    if exe:
        kw["executable_path"] = str(Path(exe).expanduser().resolve())
    browser = p.chromium.launch_persistent_context(**kw)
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


def _find_compose(page: Page, cfg: AppConfig) -> Any:
    compose = page.get_by_role("textbox", name=re.compile("Post|ポスト|いま|What| happening", re.I))
    if compose.count():
        return compose.first
    if cfg.playwright.compose_css:
        loc = page.locator(cfg.playwright.compose_css).first
        if loc.count():
            return loc
    loc = page.locator('[data-testid="tweetTextarea_0"]').first
    if loc.count():
        return loc
    return page.locator('[data-testid="tweetTextarea_0"]').first


def _click_post_button(page: Page, cfg: AppConfig) -> None:
    btn = page.get_by_role("button", name=re.compile("^Post$|^ポスト$", re.I))
    if btn.count():
        human_click_locator(page, btn.first, cfg)
        return
    if cfg.playwright.post_button_css:
        pb = page.locator(cfg.playwright.post_button_css).first
        if pb.count():
            human_click_locator(page, pb, cfg)
            return
    human_click_locator(page, page.locator('[data-testid="tweetButton"]').first, cfg)


def post_text(
    cfg: AppConfig,
    store: Store,
    body: str,
    *,
    account_id: str | None = None,
    dry_run: bool = False,
    media_paths: list[str] | None = None,
    quoted_tweet_url: str | None = None,
) -> str:
    acct = cfg.get_account(account_id)
    if dry_run:
        store.log(
            "INFO",
            f"[dry-run] would post ({len(body)} chars) quote={bool(quoted_tweet_url)}",
            account_id=acct.id,
        )
        return "dry-run: skipped"

    with sync_playwright() as p:
        ctx, _ = launch_context(p, cfg, acct.id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            if quoted_tweet_url:
                page.goto(quoted_tweet_url, wait_until="domcontentloaded")
                time.sleep(1 + random.random() * 0.8)
                rt = page.locator('[data-testid="retweet"]').first
                if not rt.count():
                    rt = page.locator('[data-testid="unretweet"]').first
                human_click_locator(page, rt, cfg)
                time.sleep(0.35 + random.random() * 0.35)
                quote_item = page.get_by_role("menuitem", name=re.compile("引用|Quote", re.I))
                if not quote_item.count():
                    quote_item = page.locator("span").filter(
                        has_text=re.compile("^引用$|^Quote$", re.I)
                    ).first
                human_click_locator(page, quote_item, cfg)
                time.sleep(0.6 + random.random() * 0.5)
            else:
                page.goto("https://x.com/compose/post", wait_until="domcontentloaded")
                time.sleep(1 + random.random())
                if "compose" not in (page.url or ""):
                    page.goto("https://x.com/home", wait_until="domcontentloaded")
                    time.sleep(1)

            compose = _find_compose(page, cfg)
            human_focus_and_type(page, compose, body, cfg)
            if media_paths:
                # ファイル選択はブラウザ API 経由（人間の「追加」クリックは UI 依存のため省略可）
                file_input = page.locator('input[type="file"]')
                mp = [str(Path(x).expanduser().resolve()) for x in media_paths]
                file_input.first.set_input_files(mp)
                time.sleep(1.2 + random.random())
            _click_post_button(page, cfg)
            time.sleep(2.2 + random.random() * 1.2)
            store.log(
                "INFO",
                "Posted via composer",
                account_id=acct.id,
                context={"chars": len(body), "quote": bool(quoted_tweet_url)},
            )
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
    w_like: float,
    w_repost: float,
    w_reply: float,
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

        score = None
        if likes is not None or reposts is not None or replies is not None:
            score = w_like * (likes or 0) + w_repost * (reposts or 0) + w_reply * (replies or 0)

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


def _refine_metrics_from_page(page: Page, article_selector: str) -> tuple[int | None, int | None, int | None]:
    art = page.locator(article_selector).first
    if not art.count():
        return None, None, None

    def m(testid: str) -> int | None:
        btn = art.locator(f'[data-testid="{testid}"]').first
        if not btn.count():
            return None
        label = btn.get_attribute("aria-label") or ""
        nums = re.findall(r"[\d,.]+[KkMm万]?|[\d,]+", label.replace(",", ""))
        for x in reversed(nums):
            v = parse_count(x)
            if v is not None:
                return v
        return None

    return m("like"), m("retweet") or m("unretweet"), m("reply")


def _passes_engagement_filter(c: EngagementCandidate, scfg: Any) -> bool:
    if scfg.keyword_contains:
        if scfg.keyword_contains.lower() not in c.body_preview.lower():
            return False
    if scfg.min_likes is not None and (c.likes or 0) < scfg.min_likes:
        return False
    if scfg.min_reposts is not None and (c.reposts or 0) < scfg.min_reposts:
        return False
    return True


def scan_timeline(
    cfg: AppConfig,
    store: Store,
    *,
    account_id: str | None = None,
    progress_callback: Any | None = None,
) -> dict[str, int]:
    tcfg = cfg.timeline_scan
    scfg = tcfg.score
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
                        page,
                        art,
                        depth,
                        feed_kind,
                        exclude_promoted=tcfg.exclude_promoted,
                        w_like=scfg.w_like,
                        w_repost=scfg.w_repost,
                        w_reply=scfg.w_reply,
                    )
                    if not cand:
                        continue
                    if cand.dedupe_key in seen:
                        continue
                    if not _passes_engagement_filter(cand, scfg):
                        continue
                    seen.add(cand.dedupe_key)
                    collected.append(cand)

                pause = (tcfg.scroll_pause_ms + random.randint(0, tcfg.scroll_jitter_ms)) / 1000
                human_scroll_wheel(page, 1600 + random.uniform(0, 800), cfg)
                time.sleep(pause)
                if progress_callback:
                    progress_callback(depth + 1, len(collected))

            fb_used = 0
            if tcfg.metric_fallback_max > 0:
                for c in list(collected):
                    if fb_used >= tcfg.metric_fallback_max:
                        break
                    if c.permalink and c.likes is None and c.reposts is None:
                        try:
                            np = ctx.new_page()
                            np.goto(c.permalink, wait_until="domcontentloaded")
                            time.sleep(1.2)
                            lk, rp, rp2 = _refine_metrics_from_page(np, tcfg.article_selector)
                            np.close()
                            c.likes = lk
                            c.reposts = rp
                            c.replies = rp2 or c.replies
                            if lk is not None or rp is not None or rp2 is not None:
                                c.score = (
                                    scfg.w_like * (c.likes or 0)
                                    + scfg.w_repost * (c.reposts or 0)
                                    + scfg.w_reply * (c.replies or 0)
                                )
                            fb_used += 1
                            if not _passes_engagement_filter(c, scfg):
                                collected.remove(c)
                        except Exception:
                            pass

            inserted = store.upsert_candidates(collected)
            store.log(
                "INFO",
                f"timeline scan: scrolls={tcfg.max_scrolls}, unique={len(collected)}, new_rows={inserted}, metric_fb={fb_used}",
                account_id=acct.id,
            )
            return {"collected": len(collected), "inserted": inserted, "metric_fallback": fb_used}
        finally:
            ctx.close()
