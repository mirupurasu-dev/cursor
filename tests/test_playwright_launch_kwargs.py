from pathlib import Path
from unittest.mock import MagicMock, patch

from x_autoposter.config import AppConfig
from x_autoposter.playwright_ops import launch_context


def test_launch_passes_executable_path(tmp_path: Path) -> None:
    fake_bin = tmp_path / "fake-chrome"
    fake_bin.write_text("#!/bin/sh\necho\n")
    fake_bin.chmod(0o755)
    cfg = AppConfig.model_validate(
        {
            "accounts": [{"id": "a", "user_data_dir": str(tmp_path / "prof")}],
            "playwright": {
                "chromium_executable": str(fake_bin),
                "extra_browser_args": ["--no-sandbox"],
            },
        }
    )
    mock_p = MagicMock()
    mock_ctx = MagicMock()
    mock_p.chromium.launch_persistent_context.return_value = mock_ctx

    launch_context(mock_p, cfg, "a")

    kw = mock_p.chromium.launch_persistent_context.call_args.kwargs
    assert kw["executable_path"] == str(fake_bin.resolve())
    assert "--no-sandbox" in kw["args"]
    assert "--disable-blink-features=AutomationControlled" in kw["args"]
