from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from x_autoposter.config import AppConfig
from x_autoposter.scheduler import within_post_window


def test_post_window_unset() -> None:
    cfg = AppConfig.model_validate(
        {
            "accounts": [{"id": "a", "user_data_dir": "/tmp/x"}],
            "rate": {},
        }
    )
    assert within_post_window(cfg) is True


def test_post_window_jst(tmp_path: Path) -> None:
    cfg = AppConfig.model_validate(
        {
            "accounts": [{"id": "a", "user_data_dir": str(tmp_path / "p")}],
            "rate": {
                "post_window_start_hour": 9,
                "post_window_end_hour": 22,
                "post_window_tz_offset_hours": 9,
            },
        }
    )
    jst = timezone(timedelta(hours=9))
    noon = datetime(2026, 3, 28, 12, 0, tzinfo=jst)
    night = datetime(2026, 3, 28, 23, 0, tzinfo=jst)

    with patch("x_autoposter.scheduler.datetime") as mdt:
        mdt.now.return_value = noon
        assert within_post_window(cfg) is True
        mdt.now.return_value = night
        assert within_post_window(cfg) is False
