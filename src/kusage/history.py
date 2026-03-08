"""SQLite history storage for usage snapshots."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kusage.config import HISTORY_DB_PATH, SNAPSHOT_INTERVAL_S
from kusage.models import UsageSnapshot

log = logging.getLogger(__name__)

_SCHEMA = """\
CREATE TABLE IF NOT EXISTS usage_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    pct_5h REAL,
    pct_7d REAL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON usage_snapshots(timestamp);
"""


class HistoryStore:
    def __init__(self, db_path: Path = HISTORY_DB_PATH) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._last_insert: datetime | None = None
        self._last_values: tuple[float | None, float | None] = (None, None)

    def record(self, pct_5h: float | None, pct_7d: float | None) -> None:
        now = datetime.now(timezone.utc)
        values_changed = (pct_5h, pct_7d) != self._last_values
        interval_elapsed = (
            self._last_insert is None
            or (now - self._last_insert).total_seconds() >= SNAPSHOT_INTERVAL_S
        )

        if not values_changed and not interval_elapsed:
            return

        self._conn.execute(
            "INSERT INTO usage_snapshots (timestamp, pct_5h, pct_7d) VALUES (?, ?, ?)",
            (now.isoformat(), pct_5h, pct_7d),
        )
        self._conn.commit()
        self._last_insert = now
        self._last_values = (pct_5h, pct_7d)

    def query(self, since: datetime) -> list[UsageSnapshot]:
        cursor = self._conn.execute(
            "SELECT timestamp, pct_5h, pct_7d FROM usage_snapshots "
            "WHERE timestamp >= ? ORDER BY timestamp",
            (since.isoformat(),),
        )
        rows = cursor.fetchall()

        # Downsample if too many points
        max_points = 500
        if len(rows) > max_points:
            step = len(rows) / max_points
            sampled = []
            i = 0.0
            while int(i) < len(rows):
                sampled.append(rows[int(i)])
                i += step
            rows = sampled

        result = []
        for ts_str, p5, p7 in rows:
            try:
                ts = datetime.fromisoformat(ts_str)
            except ValueError:
                continue
            result.append(UsageSnapshot(timestamp=ts, pct_5h=p5, pct_7d=p7))
        return result

    def prune(self, keep_days: int = 90) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        self._conn.execute(
            "DELETE FROM usage_snapshots WHERE timestamp < ?",
            (cutoff.isoformat(),),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
