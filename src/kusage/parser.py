"""Claude.ai rate-limit usage fetcher."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from kusage.config import (
    CLAUDE_CREDENTIALS_PATH,
    CLAUDE_STATE_PATH,
    KUSAGE_CLAUDE_CF_CLEARANCE_ENV,
    KUSAGE_CLAUDE_COOKIE_HEADER_ENV,
    KUSAGE_CLAUDE_SESSION_KEY_ENV,
    KUSAGE_COOKIE_HEADER_FILE,
    KUSAGE_SESSION_KEY_FILE,
)
from kusage.models import PlanInfo, RateLimitWindow, UsageState

log = logging.getLogger(__name__)

_CLAUDE_BASE_URL = "https://claude.ai"
_PERCENT_USED_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*used", re.IGNORECASE)
_RESET_IN_RE = re.compile(r"resets?\s+in\s+([^<\n\r\",]+)", re.IGNORECASE)

_PERCENT_KEYS = {
    "percent_used",
    "percentused",
    "usage_percent",
    "usagepercent",
    "session_usage_percent",
    "sessionusagepercent",
    "utilization",
    "percent",
    "percentageused",
    "percentage_used",
}

_RESET_KEYS = {
    "resets_in",
    "resetsin",
    "reset_in",
    "resetin",
    "session_resets_in",
    "sessionresetsin",
}

_RESET_AT_KEYS = {
    "resets_at",
    "resetsat",
    "next_reset_at",
    "nextresetat",
}

# Keys that hint at a window type/name
_WINDOW_TYPE_KEYS = {"type", "name", "window", "window_type", "limit_type", "duration"}


# ---------------------------------------------------------------------------
# JSON / timestamp helpers
# ---------------------------------------------------------------------------

def _read_json_file(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _parse_timestamp(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _coerce_percent(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        if 0.0 <= numeric <= 1.0:
            return round(numeric * 100.0, 1)
        if 0.0 <= numeric <= 100.0:
            return round(numeric, 1)
        return None
    if isinstance(value, str):
        match = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", value)
        if not match:
            return None
        numeric = float(match.group(1))
        return round(numeric, 1) if 0.0 <= numeric <= 100.0 else None
    return None


# ---------------------------------------------------------------------------
# Dual-window payload extraction
# ---------------------------------------------------------------------------

def _classify_window_label(obj: dict, resets_at: datetime | None) -> str:
    """Guess whether an object represents the 5h or 7d window."""
    # Check explicit type/name fields
    for key in _WINDOW_TYPE_KEYS:
        val = obj.get(key, "")
        if not isinstance(val, str):
            continue
        val_l = val.lower()
        if any(h in val_l for h in ("short", "5h", "5_hour", "5hour", "hourly")):
            return "5h"
        if any(h in val_l for h in ("long", "7d", "7_day", "7day", "daily", "weekly")):
            return "7d"

    # Check duration fields (seconds or hours)
    for dur_key in ("duration", "window_seconds", "window_duration"):
        dur = obj.get(dur_key)
        if isinstance(dur, (int, float)):
            if dur <= 24 * 3600:  # <= 24 hours in seconds
                return "5h"
            return "7d"

    # Fallback: classify by reset time proximity
    if resets_at is not None:
        delta = resets_at - datetime.now(timezone.utc)
        if delta < timedelta(hours=24):
            return "5h"
        return "7d"

    return ""


def _extract_windows_from_payload(
    payload: Any,
) -> tuple[RateLimitWindow | None, RateLimitWindow | None]:
    """Parse API response into (window_5h, window_7d).

    Strategy:
    1. Look for a list of limit objects, each with percent + reset fields.
    2. If found, classify each into 5h/7d.
    3. Fallback: generic walk for a single percent/reset pair.
    """
    candidates: list[tuple[str, float | None, datetime | None]] = []

    # Strategy 1: Look for arrays of limit/window objects
    def find_limit_arrays(node: Any) -> None:
        if isinstance(node, dict):
            for _key, value in node.items():
                if isinstance(value, list) and value:
                    # Check if items look like limit objects
                    for item in value[:10]:
                        if not isinstance(item, dict):
                            continue
                        pct = None
                        resets_at = None
                        for k, v in item.items():
                            k_l = k.lower().replace("-", "_")
                            if pct is None and k_l in _PERCENT_KEYS:
                                pct = _coerce_percent(v)
                            if resets_at is None and k_l in _RESET_AT_KEYS and isinstance(v, str):
                                resets_at = _parse_timestamp(v)
                        if pct is not None or resets_at is not None:
                            label = _classify_window_label(item, resets_at)
                            candidates.append((label, pct, resets_at))
                find_limit_arrays(value)
        elif isinstance(node, list):
            for item in node[:20]:
                find_limit_arrays(item)

    find_limit_arrays(payload)

    if candidates:
        return _assign_windows(candidates)

    # Strategy 2: Generic walk for individual percent/reset values
    all_pcts: list[float] = []
    all_resets: list[datetime] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                key_l = key.lower().replace("-", "_")
                if key_l in _PERCENT_KEYS:
                    p = _coerce_percent(value)
                    if p is not None:
                        all_pcts.append(p)
                if key_l in _RESET_AT_KEYS and isinstance(value, str):
                    dt = _parse_timestamp(value)
                    if dt is not None:
                        all_resets.append(dt)
                walk(value)
        elif isinstance(node, list):
            for item in node[:50]:
                walk(item)

    walk(payload)

    # Try to pair up found values
    if len(all_pcts) >= 2 and len(all_resets) >= 2:
        # Sort resets: shorter reset = 5h, longer = 7d
        pairs = list(zip(all_pcts, all_resets))
        pairs.sort(key=lambda x: x[1])
        w5 = RateLimitWindow(label="5h", percent_used=pairs[0][0], resets_at=pairs[0][1])
        w7 = RateLimitWindow(label="7d", percent_used=pairs[1][0], resets_at=pairs[1][1])
        return w5, w7

    if all_pcts:
        pct = all_pcts[0]
        rst = all_resets[0] if all_resets else None
        label = "5h"
        if rst and (rst - datetime.now(timezone.utc)) >= timedelta(hours=24):
            label = "7d"
        return RateLimitWindow(label=label, percent_used=pct, resets_at=rst), None

    # Strategy 3: Regex fallback on serialized payload
    try:
        text = json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(payload)

    pct_match = _PERCENT_USED_RE.search(text)
    if pct_match:
        pct = _coerce_percent(pct_match.group(1) + "%")
        reset_match = _RESET_IN_RE.search(text)
        # Can't determine resets_at from text easily, just return what we have
        if pct is not None:
            return RateLimitWindow(label="5h", percent_used=pct), None

    return None, None


def _assign_windows(
    candidates: list[tuple[str, float | None, datetime | None]],
) -> tuple[RateLimitWindow | None, RateLimitWindow | None]:
    """Assign candidates to 5h and 7d windows."""
    w5: RateLimitWindow | None = None
    w7: RateLimitWindow | None = None

    for label, pct, rst in candidates:
        if label == "5h" and w5 is None:
            w5 = RateLimitWindow(label="5h", percent_used=pct, resets_at=rst)
        elif label == "7d" and w7 is None:
            w7 = RateLimitWindow(label="7d", percent_used=pct, resets_at=rst)

    # Handle unlabeled candidates
    unlabeled = [(pct, rst) for label, pct, rst in candidates if not label]
    if unlabeled:
        # Sort by reset time - shorter first
        unlabeled.sort(key=lambda x: x[1] or datetime.max.replace(tzinfo=timezone.utc))
        for pct, rst in unlabeled:
            if w5 is None:
                w5 = RateLimitWindow(label="5h", percent_used=pct, resets_at=rst)
            elif w7 is None:
                w7 = RateLimitWindow(label="7d", percent_used=pct, resets_at=rst)

    return w5, w7


# ---------------------------------------------------------------------------
# Local plan metadata
# ---------------------------------------------------------------------------

def _load_local_plan_metadata() -> tuple[PlanInfo | None, str]:
    state = _read_json_file(CLAUDE_STATE_PATH)
    creds = _read_json_file(CLAUDE_CREDENTIALS_PATH)

    oauth_account = state.get("oauthAccount")
    oauth_creds = creds.get("claudeAiOauth")

    if not isinstance(oauth_account, dict):
        oauth_account = {}
    if not isinstance(oauth_creds, dict):
        oauth_creds = {}

    info = PlanInfo()
    info.subscription_type = str(oauth_creds.get("subscriptionType") or "")
    info.rate_limit_tier = str(oauth_creds.get("rateLimitTier") or "")
    info.billing_type = str(oauth_account.get("billingType") or "")

    extra_usage = oauth_account.get("hasExtraUsageEnabled")
    if isinstance(extra_usage, bool):
        info.has_extra_usage_enabled = extra_usage

    if not info.rate_limit_tier:
        info.rate_limit_tier = str(oauth_account.get("rateLimitTier") or "")

    org_uuid = str(
        oauth_account.get("organizationUuid")
        or creds.get("organizationUuid")
        or ""
    )

    has_data = any([
        info.subscription_type,
        info.rate_limit_tier,
        info.billing_type,
        info.has_extra_usage_enabled is not None,
        org_uuid,
    ])
    return (info if has_data else None), org_uuid


# ---------------------------------------------------------------------------
# Cookie / session handling
# ---------------------------------------------------------------------------

def _read_session_value(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_session_value(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _delete_session_value(path: Path) -> None:
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def _normalize_cookie_header(cookie_header: str) -> str:
    cookie_header = " ".join(cookie_header.strip().splitlines())
    return re.sub(r"^\s*cookie\s*:\s*", "", cookie_header, flags=re.IGNORECASE)


def _normalize_cookie_value(name: str, value: str) -> str:
    value = value.strip()
    pattern = rf"^\s*{re.escape(name)}\s*=\s*"
    return re.sub(pattern, "", value, flags=re.IGNORECASE)


def _build_cookie_header(session_key: str, cf_clearance: str = "") -> str:
    parts = [f"sessionKey={session_key}"]
    if cf_clearance:
        parts.append(f"cf_clearance={cf_clearance}")
    return "; ".join(parts)


def has_saved_session() -> bool:
    """Return whether any locally stored session file is present and non-empty."""
    cookie_header = _normalize_cookie_header(_read_session_value(KUSAGE_COOKIE_HEADER_FILE))
    if cookie_header:
        return True

    session_key = _normalize_cookie_value(
        "sessionKey",
        _read_session_value(KUSAGE_SESSION_KEY_FILE),
    )
    return bool(session_key)


def save_session(
    *,
    cookie_header: str = "",
    session_key: str = "",
    cf_clearance: str = "",
) -> None:
    """Persist a Claude web session in local config files."""
    cookie_header = _normalize_cookie_header(cookie_header)
    session_key = _normalize_cookie_value("sessionKey", session_key)
    cf_clearance = _normalize_cookie_value("cf_clearance", cf_clearance)

    if cookie_header:
        _write_session_value(KUSAGE_COOKIE_HEADER_FILE, cookie_header)
        _delete_session_value(KUSAGE_SESSION_KEY_FILE)
        return

    if not session_key:
        raise ValueError("Provide either a cookie header or a session key.")

    if cf_clearance:
        _write_session_value(
            KUSAGE_COOKIE_HEADER_FILE,
            _build_cookie_header(session_key, cf_clearance),
        )
        _delete_session_value(KUSAGE_SESSION_KEY_FILE)
        return

    _write_session_value(KUSAGE_SESSION_KEY_FILE, session_key)
    _delete_session_value(KUSAGE_COOKIE_HEADER_FILE)


def _load_cookie_header() -> tuple[str | None, str]:
    cookie_header = _normalize_cookie_header(os.getenv(KUSAGE_CLAUDE_COOKIE_HEADER_ENV, ""))
    if cookie_header:
        return cookie_header, "env-cookie-header"

    session_key = _normalize_cookie_value(
        "sessionKey",
        os.getenv(KUSAGE_CLAUDE_SESSION_KEY_ENV, ""),
    )
    if session_key:
        cf_clearance = _normalize_cookie_value(
            "cf_clearance",
            os.getenv(KUSAGE_CLAUDE_CF_CLEARANCE_ENV, ""),
        )
        return _build_cookie_header(session_key, cf_clearance), "env-session-key"

    if KUSAGE_COOKIE_HEADER_FILE.exists():
        cookie_header = _normalize_cookie_header(_read_session_value(KUSAGE_COOKIE_HEADER_FILE))
        if cookie_header:
            return cookie_header, "file-cookie-header"

    if KUSAGE_SESSION_KEY_FILE.exists():
        session_key = _normalize_cookie_value(
            "sessionKey",
            _read_session_value(KUSAGE_SESSION_KEY_FILE),
        )
        if session_key:
            return _build_cookie_header(session_key), "file-session-key"

    if not session_key:
        return None, ""

    return None, ""


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _http_get(path: str, cookie_header: str, accept: str) -> str | None:
    req = Request(
        _CLAUDE_BASE_URL + path,
        headers={
            "Accept": accept,
            "Cookie": cookie_header,
            "Referer": "https://claude.ai/settings/usage",
            "User-Agent": "KUsage/0.2",
        },
        method="GET",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        log.debug("claude.ai request failed (%s): %s", exc.code, path)
        return None
    except URLError:
        log.debug("claude.ai request error: %s", path)
        return None


def _fetch_json(path: str, cookie_header: str) -> Any | None:
    text = _http_get(path, cookie_header, "application/json")
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# Live usage fetch
# ---------------------------------------------------------------------------

def _fetch_live_usage(
    cookie_header: str, org_uuid: str,
) -> tuple[RateLimitWindow | None, RateLimitWindow | None]:
    endpoints: list[str] = []
    if org_uuid:
        org = quote(org_uuid, safe="")
        endpoints.extend([
            f"/api/organizations/{org}/unified_limits_utilization",
            f"/api/organizations/{org}/subscription_status",
            f"/api/organizations/{org}/subscription_details",
            f"/api/organizations/{org}/usage",
            f"/api/organizations/{org}/usage_limits",
        ])

    endpoints.extend([
        "/api/account",
        "/api/account?statsig_hashing_algorithm=djb2",
        "/api/bootstrap?statsig_hashing_algorithm=djb2&growthbook_format=sdk",
    ])

    for path in endpoints:
        payload = _fetch_json(path, cookie_header)
        if payload is None:
            continue

        w5, w7 = _extract_windows_from_payload(payload)
        if w5 is not None or w7 is not None:
            return w5, w7

    # HTML fallback
    html = _http_get("/settings/usage", cookie_header, "text/html")
    if html:
        pct_match = _PERCENT_USED_RE.search(html)
        if pct_match:
            pct = _coerce_percent(pct_match.group(1) + "%")
            if pct is not None:
                return RateLimitWindow(label="5h", percent_used=pct), None

    return None, None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_usage() -> UsageState:
    """Fetch rate-limit usage from claude.ai. Returns the full app state."""
    plan_info, org_uuid = _load_local_plan_metadata()

    cookie_header, session_source = _load_cookie_header()
    if not cookie_header:
        return UsageState(
            plan=plan_info,
            session_source=session_source,
            last_error=(
                "No Claude web session is configured. Use Set Session in KUsage, set "
                f"{KUSAGE_CLAUDE_COOKIE_HEADER_ENV} or {KUSAGE_CLAUDE_SESSION_KEY_ENV}, "
                "or store the value in ~/.config/kusage/claude_cookie_header "
                "or ~/.config/kusage/claude_session_key."
            ),
        )

    w5, w7 = _fetch_live_usage(cookie_header, org_uuid)

    state = UsageState(
        window_5h=w5,
        window_7d=w7,
        plan=plan_info,
        session_source=session_source,
        last_fetched=datetime.now(timezone.utc),
        is_signed_in=True,
    )

    if w5 is None and w7 is None:
        state.last_error = "Could not retrieve usage data from claude.ai."

    return state


def sign_out() -> None:
    """Clear locally stored session credentials."""
    for path in (KUSAGE_COOKIE_HEADER_FILE, KUSAGE_SESSION_KEY_FILE):
        _delete_session_value(path)
