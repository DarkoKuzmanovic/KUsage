"""Data models for Claude rate-limit monitoring."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass
class RateLimitWindow:
    """A single rate-limit window (e.g., 5-hour or 7-day)."""

    label: str  # "5h" or "7d"
    percent_used: float | None = None  # 0.0-100.0
    resets_at: datetime | None = None  # UTC timestamp

    @property
    def reset_countdown(self) -> str:
        if self.resets_at is None:
            return ""
        delta = self.resets_at - datetime.now(timezone.utc)
        total_minutes = int(delta.total_seconds() // 60)
        if total_minutes <= 0:
            return "Now"
        if total_minutes < 60:
            return f"{total_minutes} min"
        hours, minutes = divmod(total_minutes, 60)
        if hours < 48:
            return f"{hours} hr, {minutes} min"
        days, hours = divmod(hours, 24)
        return f"{days} day, {hours} hr"

    @property
    def bar_color_key(self) -> str:
        if self.percent_used is None:
            return "border"
        if self.percent_used < 50.0:
            return "bar_green"
        if self.percent_used < 80.0:
            return "bar_orange"
        return "bar_red"


@dataclass
class UsageSnapshot:
    """A point-in-time snapshot of both windows, stored in SQLite."""

    timestamp: datetime
    pct_5h: float | None = None
    pct_7d: float | None = None


@dataclass
class PlanInfo:
    """Static plan metadata from local config files."""

    subscription_type: str = ""
    rate_limit_tier: str = ""
    billing_type: str = ""
    has_extra_usage_enabled: bool | None = None


@dataclass
class UsageState:
    """The full app state passed from parser to UI."""

    window_5h: RateLimitWindow | None = None
    window_7d: RateLimitWindow | None = None
    plan: PlanInfo | None = None
    session_source: str = ""
    last_fetched: datetime | None = None
    last_error: str = ""
    is_signed_in: bool = False
