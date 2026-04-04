from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DashboardConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    secret_token: str | None = None
    # If true, bind 0.0.0.0 so phones on the same LAN can open the dashboard (use token + HTTPS reverse proxy for real exposure)
    bind_all_interfaces: bool = False


class EngagementScoreConfig(BaseModel):
    """Synthetic score: w_like * likes + w_repost * reposts + w_reply * replies."""

    w_like: float = 1.0
    w_repost: float = 2.0
    w_reply: float = 0.5
    min_likes: int | None = None
    min_reposts: int | None = None
    keyword_contains: str | None = None


class TimelineScanConfig(BaseModel):
    feed_url: str = "https://x.com/home"
    max_scrolls: int = 25
    scroll_pause_ms: int = 1200
    scroll_jitter_ms: int = 400
    max_items: int = 200
    exclude_promoted: bool = True
    article_selector: str = 'article[data-testid="tweet"]'
    metric_fallback_max: int = 0
    score: EngagementScoreConfig = Field(default_factory=EngagementScoreConfig)


class RateConfig(BaseModel):
    min_interval_seconds: int = 90
    max_posts_per_day: int = 50
    jitter_seconds: int = 45
    # Optional posting window in account local time (e.g. JST). None = no restriction.
    post_window_start_hour: int | None = None
    post_window_end_hour: int | None = None
    post_window_tz_offset_hours: int = 9


class PostConfig(BaseModel):
    max_retries: int = 2
    retry_delay_seconds: int = 45


class GrowthTemplate(BaseModel):
    id: str
    enabled: bool = True
    text: str


class GrowthConfig(BaseModel):
    min_interval_minutes: int = 240
    max_per_day: int = 6
    rotation: Literal["sequential", "random"] = "sequential"
    similarity_recent_jobs: int = 8
    templates: list[GrowthTemplate] = Field(default_factory=list)


class AccountConfig(BaseModel):
    id: str
    label: str = ""
    user_data_dir: str


class PlaywrightConfig(BaseModel):
    headless: bool = False
    timeout_ms: int = 45000
    # Termux / custom Chromium: path to chrome or chromium binary (or env X_AUTOPOSTER_CHROMIUM)
    chromium_executable: str | None = None
    # Appended to default args (e.g. Termux: --no-sandbox, --disable-dev-shm-usage)
    extra_browser_args: list[str] = Field(default_factory=list)
    # Optional CSS for composer when role-based lookup fails
    compose_css: str | None = '[data-testid="tweetTextarea_0"]'
    post_button_css: str | None = '[data-testid="tweetButton"]'
    # Human-like pointer: curved moves + mouse.click (CDP), not element.click()
    human_like: bool = True
    human_mouse_steps_min: int = 12
    human_mouse_steps_max: int = 28
    human_mouse_curve_px_max: float = 48.0
    human_move_step_delay_ms_max: int = 12
    human_click_jitter_ratio: float = 0.18
    pre_click_hover_ms_min: int = 40
    pre_click_hover_ms_max: int = 220
    click_delay_ms_min: int = 55
    click_delay_ms_max: int = 180
    type_delay_ms_min: int = 18
    type_delay_ms_max: int = 95
    # Select-all before typing: Control+a or Meta+a (darwin)
    select_all_modifier: Literal["control", "meta", "auto"] = "auto"


class AppConfig(BaseModel):
    data_dir: str = "./data"
    require_post_approval: bool = False
    growth_phase: bool = True
    # Variables for {{date}}, {{datetime}} in growth templates and scheduled posts
    template_variables: dict[str, str] = Field(default_factory=dict)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    accounts: list[AccountConfig] = Field(default_factory=list)
    timeline_scan: TimelineScanConfig = Field(default_factory=TimelineScanConfig)
    rate: RateConfig = Field(default_factory=RateConfig)
    post: PostConfig = Field(default_factory=PostConfig)
    growth: GrowthConfig = Field(default_factory=GrowthConfig)
    playwright: PlaywrightConfig = Field(default_factory=PlaywrightConfig)

    def resolve_data_dir(self) -> Path:
        return Path(self.data_dir).expanduser().resolve()

    def default_account(self) -> AccountConfig:
        if not self.accounts:
            raise ValueError("config has no accounts[]; add at least one account in config.yaml")
        return self.accounts[0]

    def get_account(self, account_id: str | None) -> AccountConfig:
        if not account_id:
            return self.default_account()
        for a in self.accounts:
            if a.id == account_id:
                return a
        raise ValueError(f"unknown account id: {account_id}")


def load_config(path: Path | None = None) -> AppConfig:
    p = path or Path("config.yaml")
    if not p.exists():
        raise FileNotFoundError(
            f"Missing {p}. Copy config.example.yaml to config.yaml and edit."
        )
    with p.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return AppConfig.model_validate(raw)


class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="X_AUTOPOSTER_", extra="ignore")
    config_path: Path | None = None
