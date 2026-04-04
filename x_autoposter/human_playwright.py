"""
Mouse movement and clicks that resemble real pointer input (CDP mouse.*),
avoiding locator.click() / element.click() which can look synthetic.
"""

from __future__ import annotations

import math
import random
import sys
import time
from playwright.sync_api import Locator, Page

from x_autoposter.config import AppConfig

_last_mouse_xy: dict[int, tuple[float, float]] = {}


def _page_key(page: Page) -> int:
    return id(page)


def _viewport_center(page: Page) -> tuple[float, float]:
    vp = page.viewport_size
    if not vp:
        return 640.0, 360.0
    return vp["width"] / 2, vp["height"] / 2


def _mouse_start(page: Page) -> tuple[float, float]:
    return _last_mouse_xy.get(_page_key(page), _viewport_center(page))


def _mouse_set(page: Page, x: float, y: float) -> None:
    _last_mouse_xy[_page_key(page)] = (x, y)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _target_point_in_box(box: dict[str, float], cfg: AppConfig) -> tuple[float, float]:
    j = cfg.playwright.human_click_jitter_ratio
    tx = box["x"] + box["width"] * random.uniform(j, 1.0 - j)
    ty = box["y"] + box["height"] * random.uniform(j, 1.0 - j)
    return tx, ty


def _select_all_combo(cfg: AppConfig) -> str:
    m = cfg.playwright.select_all_modifier
    if m == "meta":
        return "Meta+a"
    if m == "control":
        return "Control+a"
    return "Meta+a" if sys.platform == "darwin" else "Control+a"


def human_move_to(
    page: Page,
    x: float,
    y: float,
    cfg: AppConfig,
) -> None:
    """Move pointer along a slightly curved path with per-step delays."""
    if not cfg.playwright.human_like:
        page.mouse.move(x, y)
        _mouse_set(page, x, y)
        return

    sx, sy = _mouse_start(page)
    n_lo = cfg.playwright.human_mouse_steps_min
    n_hi = cfg.playwright.human_mouse_steps_max
    steps = max(3, random.randint(n_lo, n_hi))

    dx, dy = x - sx, y - sy
    dist = math.hypot(dx, dy) or 1.0
    px, py = -dy / dist, dx / dist
    curve = random.uniform(0, cfg.playwright.human_mouse_curve_px_max)
    if random.random() < 0.5:
        curve = -curve

    max_step_ms = cfg.playwright.human_move_step_delay_ms_max / 1000.0

    for i in range(1, steps + 1):
        t = i / steps
        ease = t * t * (3.0 - 2.0 * t)
        bx = sx + dx * ease
        by = sy + dy * ease
        wobble = math.sin(math.pi * t) * curve
        mx = bx + px * wobble + random.uniform(-2.0, 2.0)
        my = by + py * wobble + random.uniform(-2.0, 2.0)
        vp = page.viewport_size or {"width": 1280, "height": 720}
        mx = _clamp(mx, 2.0, vp["width"] - 2.0)
        my = _clamp(my, 2.0, vp["height"] - 2.0)
        page.mouse.move(mx, my)
        time.sleep(random.uniform(0.001, max_step_ms))

    page.mouse.move(x, y)
    _mouse_set(page, x, y)


def human_click_at(
    page: Page,
    x: float,
    y: float,
    cfg: AppConfig,
) -> None:
    """Move to (x,y), brief hover, then mousedown/mouseup with hold delay."""
    human_move_to(page, x, y, cfg)
    time.sleep(
        random.uniform(
            cfg.playwright.pre_click_hover_ms_min / 1000.0,
            cfg.playwright.pre_click_hover_ms_max / 1000.0,
        )
    )
    d = random.randint(cfg.playwright.click_delay_ms_min, cfg.playwright.click_delay_ms_max)
    page.mouse.click(x, y, delay=d)
    _mouse_set(page, x, y)
    time.sleep(random.uniform(0.05, 0.18))


def human_click_locator(page: Page, locator: Locator, cfg: AppConfig) -> None:
    """Scroll into view, pick a point inside the element, human-like click."""
    locator.scroll_into_view_if_needed(timeout=cfg.playwright.timeout_ms)
    box = locator.bounding_box()
    if not box:
        raise RuntimeError("human_click_locator: no bounding box (element not visible?)")
    tx, ty = _target_point_in_box(box, cfg)
    human_click_at(page, tx, ty, cfg)


def human_focus_and_type(page: Page, locator: Locator, text: str, cfg: AppConfig) -> None:
    """Click into field (human mouse), select all, type with per-key delays."""
    human_click_locator(page, locator, cfg)
    time.sleep(random.uniform(0.08, 0.2))
    page.keyboard.press(_select_all_combo(cfg))
    time.sleep(random.uniform(0.04, 0.12))
    if not cfg.playwright.human_like:
        page.keyboard.insert_text(text)
        return
    lo, hi = cfg.playwright.type_delay_ms_min, cfg.playwright.type_delay_ms_max
    for ch in text:
        if ch == "\n":
            page.keyboard.press("Enter")
            time.sleep(random.uniform(lo / 1000.0, hi / 1000.0))
            continue
        if ord(ch) < 32 and ch != "\t":
            continue
        if ch == "\t":
            page.keyboard.press("Tab")
            time.sleep(random.uniform(lo / 1000.0, hi / 1000.0))
            continue
        if len(ch.encode("utf-8")) > 1 or not ch.isprintable():
            page.keyboard.insert_text(ch)
            time.sleep(random.uniform(lo / 1000.0, hi / 1000.0))
        else:
            page.keyboard.type(ch, delay=random.randint(lo, hi))
        if random.random() < 0.03:
            time.sleep(random.uniform(0.08, 0.22))


def human_scroll_wheel(page: Page, delta_y: float, cfg: AppConfig) -> None:
    """Wheel with slight variation (still CDP wheel event)."""
    if not cfg.playwright.human_like:
        page.mouse.wheel(0, delta_y)
        return
    n = random.randint(2, 5)
    part = delta_y / n
    for _ in range(n):
        page.mouse.wheel(0, part + random.uniform(-40, 40))
        time.sleep(random.uniform(0.04, 0.12))
