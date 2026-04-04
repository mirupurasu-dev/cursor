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


class TimelineScanConfig(BaseModel):
    feed_url: str = "https://x.com/home"
    max_scrolls: int = 25
    scroll_pause_ms: int = 1200
    scroll_jitter_ms: int = 400
    max_items: int = 200
    exclude_promoted: bool = True
    article_selector: str = 'article[data-testid="tweet"]'
    metric_fallback_max: int = 0


class RateConfig(BaseModel):
    min_interval_seconds: int = 90
    max_posts_per_day: int = 50
    jitter_seconds: int = 45


class GrowthTemplate(BaseModel):
    id: str
    enabled: bool = True
    text: str


class GrowthConfig(BaseModel):
    min_interval_minutes: int = 240
    max_per_day: int = 6
    rotation: Literal["sequential", "random"] = "sequential"
    templates: list[GrowthTemplate] = Field(default_factory=list)


class AccountConfig(BaseModel):
    id: str
    label: str = ""
    user_data_dir: str


class PlaywrightConfig(BaseModel):
    headless: bool = False
    timeout_ms: int = 45000


class AppConfig(BaseModel):
    data_dir: str = "./data"
    require_post_approval: bool = False
    growth_phase: bool = True
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    accounts: list[AccountConfig] = Field(default_factory=list)
    timeline_scan: TimelineScanConfig = Field(default_factory=TimelineScanConfig)
    rate: RateConfig = Field(default_factory=RateConfig)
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
