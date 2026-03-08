"""System tray application — rate-limit monitor for KDE Plasma."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QDialog, QMenu, QSystemTrayIcon

from kusage.config import COLORS, REFRESH_INTERVAL_MS
from kusage.dashboard import AboutDialog, DashboardPopup, SessionSetupDialog
from kusage.history import HistoryStore
from kusage.models import UsageState
from kusage.parser import fetch_usage, has_saved_session, save_session, sign_out

log = logging.getLogger(__name__)

# Range label -> hours
_RANGE_HOURS = {"1h": 1, "6h": 6, "1d": 24, "7d": 168, "30d": 720}


def _threshold_color(pct: float | None) -> str:
    if pct is None:
        return COLORS.border
    if pct < 50.0:
        return COLORS.bar_green
    if pct < 80.0:
        return COLORS.bar_orange
    return COLORS.bar_red


def _render_tray_icon(pct_5h: float | None, pct_7d: float | None) -> QIcon:
    """Render a dynamic tray icon with dual mini progress bars."""
    icon = QIcon()
    for size in (22, 32, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        label_w = int(size * 0.42)
        bar_left = label_w + 2
        bar_w = size - bar_left - 1
        bar_h = max(3, size // 6)
        font_size = max(6, size // 5)

        for i, (label, pct) in enumerate([("5h", pct_5h), ("7d", pct_7d)]):
            y_center = int(size * (0.3 if i == 0 else 0.7))

            # Label — use system text color
            painter.setPen(QColor(COLORS.text_primary))
            font = QApplication.font()
            font.setPixelSize(font_size)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                0, y_center - bar_h, label_w, bar_h * 2,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

            # Bar background
            bar_y = y_center - bar_h // 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.bar_bg))
            painter.drawRoundedRect(bar_left, bar_y, bar_w, bar_h, bar_h // 2, bar_h // 2)

            # Bar fill
            if pct is not None and pct > 0:
                fill_w = max(bar_h, int(bar_w * min(pct, 100.0) / 100.0))
                painter.setBrush(QColor(_threshold_color(pct)))
                painter.drawRoundedRect(bar_left, bar_y, fill_w, bar_h, bar_h // 2, bar_h // 2)

        painter.end()
        icon.addPixmap(pixmap)
    return icon


class KUsageTray:
    """KUsage system tray controller."""

    def __init__(self, app: QApplication):
        self._app = app
        self._state = UsageState()
        self._history = HistoryStore()

        # Tray icon
        self._tray = QSystemTrayIcon(_render_tray_icon(None, None), app)
        self._tray.setToolTip("KUsage — loading...")
        self._tray.activated.connect(self._on_activated)

        # Context menu
        menu = QMenu()
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: {COLORS.bg_elevated};
                color: {COLORS.text_primary};
                border: 1px solid {COLORS.border};
                border-radius: 8px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 6px 24px 6px 12px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background-color: {COLORS.bg_hover};
            }}
            QMenu::separator {{
                height: 1px;
                background: {COLORS.border_subtle};
                margin: 4px 8px;
            }}
        """)

        refresh_action = QAction("Refresh", menu)
        refresh_action.triggered.connect(self._refresh)
        menu.addAction(refresh_action)

        set_session_action = QAction("Set Session", menu)
        set_session_action.triggered.connect(self._on_session_setup)
        menu.addAction(set_session_action)

        self._clear_session_action = QAction("Clear Saved Session", menu)
        self._clear_session_action.triggered.connect(self._on_sign_out)
        menu.addAction(self._clear_session_action)

        about_action = QAction("About KUsage", menu)
        about_action.triggered.connect(self._on_about)
        menu.addAction(about_action)

        menu.addSeparator()

        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(app.quit)
        menu.addAction(quit_action)

        self._tray.setContextMenu(menu)

        # Dashboard popup
        self._dashboard = DashboardPopup()
        self._dashboard.refresh_requested.connect(self._refresh)
        self._dashboard.session_setup_requested.connect(self._on_session_setup)
        self._dashboard.sign_out_requested.connect(self._on_sign_out)
        self._dashboard.range_changed.connect(self._on_range_changed)

        # Refresh timer
        self._timer = QTimer()
        self._timer.timeout.connect(self._refresh)
        self._timer.start(REFRESH_INTERVAL_MS)

        # Prune old history on startup
        self._history.prune()

        # Initial load
        self._refresh()
        self._tray.show()

        log.info("KUsage tray started")

    def _refresh(self):
        try:
            self._state = fetch_usage()
        except Exception:
            log.exception("Failed to refresh usage data")
            return

        pct_5h = self._state.window_5h.percent_used if self._state.window_5h else None
        pct_7d = self._state.window_7d.percent_used if self._state.window_7d else None

        # Record to history
        self._history.record(pct_5h, pct_7d)

        # Update tray icon
        self._tray.setIcon(_render_tray_icon(pct_5h, pct_7d))
        self._update_tooltip()

        # Update dashboard
        self._dashboard.set_state(self._state)
        self._dashboard.set_saved_session_available(has_saved_session())
        self._clear_session_action.setEnabled(has_saved_session())
        self._load_chart_data()

    def _update_tooltip(self):
        parts = ["KUsage"]
        if self._state.window_5h and self._state.window_5h.percent_used is not None:
            parts.append(f"5h: {self._state.window_5h.percent_used:.0f}%")
        if self._state.window_7d and self._state.window_7d.percent_used is not None:
            parts.append(f"7d: {self._state.window_7d.percent_used:.0f}%")
        if len(parts) == 1:
            if self._state.last_error:
                parts.append(self._state.last_error[:80])
            else:
                parts.append("No data")
        self._tray.setToolTip(" | ".join(parts))

    def _load_chart_data(self):
        hours = _RANGE_HOURS.get(self._dashboard.selected_range, 24)
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        snapshots = self._history.query(since)
        self._dashboard.set_history(snapshots)

    def _on_range_changed(self, _range_label: str):
        self._load_chart_data()

    def _on_session_setup(self):
        dialog = SessionSetupDialog()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        cookie_header, session_key, cf_clearance = dialog.session_values()
        try:
            save_session(
                cookie_header=cookie_header,
                session_key=session_key,
                cf_clearance=cf_clearance,
            )
        except ValueError as exc:
            log.warning("Invalid session configuration: %s", exc)
            return

        self._refresh()

    def _on_sign_out(self):
        sign_out()
        self._refresh()

    def _on_about(self):
        dialog = AboutDialog(session_source=self._state.session_source)
        dialog.exec()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.MiddleClick,
        ):
            tray_rect = self._tray.geometry()
            log.info("Tray activated: reason=%s geometry=%s", reason, tray_rect)
            self._dashboard.toggle_at_tray(tray_rect)
