from pathlib import Path
from unittest.mock import MagicMock, patch

from x_autoposter.config import AppConfig
from x_autoposter.human_playwright import human_click_at, human_move_to


def test_human_move_to_calls_mouse_move(tmp_path: Path) -> None:
    cfg = AppConfig.model_validate(
        {
            "accounts": [{"id": "a", "user_data_dir": str(tmp_path / "p")}],
            "playwright": {"human_like": True},
        }
    )
    page = MagicMock()
    page.viewport_size = {"width": 800, "height": 600}
    page.mouse.move = MagicMock()
    with patch("x_autoposter.human_playwright.time.sleep"):
        human_move_to(page, 100.0, 200.0, cfg)
    assert page.mouse.move.call_count >= 3


def test_human_click_at_uses_mouse_click_with_delay(tmp_path: Path) -> None:
    cfg = AppConfig.model_validate(
        {
            "accounts": [{"id": "a", "user_data_dir": str(tmp_path / "p")}],
            "playwright": {"human_like": True},
        }
    )
    page = MagicMock()
    page.viewport_size = {"width": 800, "height": 600}
    page.mouse.move = MagicMock()
    page.mouse.click = MagicMock()
    with patch("x_autoposter.human_playwright.time.sleep"):
        human_click_at(page, 50.0, 50.0, cfg)
    page.mouse.click.assert_called_once()
    _, kwargs = page.mouse.click.call_args
    assert "delay" in kwargs
    assert kwargs["delay"] >= cfg.playwright.click_delay_ms_min
