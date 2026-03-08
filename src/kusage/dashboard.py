"""Dashboard popup widget — rate-limit monitor shown on tray icon click."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QTimer,
    QT_VERSION_STR,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from PyQt6 import QtCore

log = logging.getLogger(__name__)

from kusage.config import AUTOSTART_DESKTOP_PATH, COLORS
from kusage import __version__
from kusage.models import RateLimitWindow, UsageSnapshot, UsageState

# Shadow margin so the drop-shadow is not clipped
_SHADOW_RADIUS = 16
_SHADOW_MARGIN = _SHADOW_RADIUS + 4

# Gap between popup and tray icon
_TRAY_GAP = 8


def _sys_font(size: int = -1, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Return the system font at the given size & weight."""
    f = QApplication.font()
    if size > 0:
        f.setPointSize(size)
    f.setWeight(weight)
    return f


def _css() -> str:
    """Base stylesheet using dynamic palette colors."""
    return f"""
        QWidget {{
            background-color: transparent;
            color: {COLORS.text_primary};
        }}
        QLabel {{
            background: transparent;
            border: none;
        }}
    """


# ---------------------------------------------------------------------------
# Autostart helpers
# ---------------------------------------------------------------------------

def is_autostart_enabled() -> bool:
    return AUTOSTART_DESKTOP_PATH.exists()


def set_autostart(enabled: bool) -> None:
    if enabled:
        AUTOSTART_DESKTOP_PATH.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART_DESKTOP_PATH.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=KUsage\n"
            "Comment=Claude usage rate-limit monitor\n"
            "Exec=kusage\n"
            "Icon=utilities-system-monitor\n"
            "Terminal=false\n"
            "Categories=Utility;\n"
            "X-KDE-autostart-phase=2\n"
        )
    elif AUTOSTART_DESKTOP_PATH.exists():
        AUTOSTART_DESKTOP_PATH.unlink()


# ---------------------------------------------------------------------------
# Session setup dialog
# ---------------------------------------------------------------------------

class SessionSetupDialog(QDialog):
    """Small dialog for storing a Claude web session locally."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Set Claude Session")
        self.setModal(True)
        self.setFixedWidth(420)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {COLORS.bg_primary};
                color: {COLORS.text_primary};
            }}
            QLabel {{
                color: {COLORS.text_primary};
                background: transparent;
            }}
            QLineEdit, QPlainTextEdit {{
                background-color: {COLORS.bg_secondary};
                color: {COLORS.text_primary};
                border: 1px solid {COLORS.border};
                border-radius: 6px;
                padding: 8px;
            }}
            QLineEdit:focus, QPlainTextEdit:focus {{
                border-color: {COLORS.accent};
            }}
            QPushButton {{
                background-color: {COLORS.bg_elevated};
                color: {COLORS.text_secondary};
                border: 1px solid {COLORS.border};
                border-radius: 6px;
                padding: 6px 14px;
            }}
            QPushButton:hover {{
                background-color: {COLORS.bg_hover};
                color: {COLORS.text_primary};
                border-color: {COLORS.accent};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        intro = QLabel(
            "Paste either a full Cookie header or a sessionKey. If both are "
            "provided, the Cookie header wins."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        note = QLabel(
            "Saved session files are browser-agnostic, but environment variables still take precedence over them."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {COLORS.text_secondary};")
        layout.addWidget(note)

        helper = QLabel(
            "Devtools tip: open claude.ai, inspect Cookies for https://claude.ai in your browser devtools, then copy sessionKey and cf_clearance."
        )
        helper.setWordWrap(True)
        helper.setFont(_sys_font(8))
        helper.setStyleSheet(f"color: {COLORS.text_muted};")
        layout.addWidget(helper)

        cookie_label = QLabel("Cookie header")
        cookie_label.setFont(_sys_font(9, QFont.Weight.DemiBold))
        layout.addWidget(cookie_label)

        self._cookie_header = QPlainTextEdit()
        self._cookie_header.setPlaceholderText("sessionKey=...; cf_clearance=...")
        self._cookie_header.setFixedHeight(74)
        layout.addWidget(self._cookie_header)

        session_label = QLabel("Session key")
        session_label.setFont(_sys_font(9, QFont.Weight.DemiBold))
        layout.addWidget(session_label)

        self._session_key = QLineEdit()
        self._session_key.setPlaceholderText("sessionKey value")
        layout.addWidget(self._session_key)

        clearance_label = QLabel("cf_clearance (optional)")
        clearance_label.setFont(_sys_font(9, QFont.Weight.DemiBold))
        layout.addWidget(clearance_label)

        self._cf_clearance = QLineEdit()
        self._cf_clearance.setPlaceholderText("cf_clearance value")
        layout.addWidget(self._cf_clearance)

        self._error_label = QLabel("")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        self._error_label.setStyleSheet(f"color: {COLORS.danger};")
        layout.addWidget(self._error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_button is not None:
            save_button.setText("Save Session")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def session_values(self) -> tuple[str, str, str]:
        return (
            self._cookie_header.toPlainText().strip(),
            self._session_key.text().strip(),
            self._cf_clearance.text().strip(),
        )

    def _on_accept(self) -> None:
        cookie_header, session_key, _cf_clearance = self.session_values()
        if cookie_header and "sessionKey=" not in cookie_header:
            self._show_error("The Cookie header must include a sessionKey entry.")
            return
        if not cookie_header and not session_key:
            self._show_error("Provide either a Cookie header or a session key.")
            return
        self.accept()

    def _show_error(self, message: str) -> None:
        self._error_label.setText(message)
        self._error_label.setVisible(True)


class AboutDialog(QDialog):
    """Small in-app About window."""

    def __init__(self, session_source: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("About KUsage")
        self.setModal(True)
        self.setFixedWidth(400)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {COLORS.bg_primary};
                color: {COLORS.text_primary};
            }}
            QLabel {{
                color: {COLORS.text_primary};
                background: transparent;
            }}
            QPushButton {{
                background-color: {COLORS.bg_elevated};
                color: {COLORS.text_secondary};
                border: 1px solid {COLORS.border};
                border-radius: 6px;
                padding: 6px 14px;
            }}
            QPushButton:hover {{
                background-color: {COLORS.bg_hover};
                color: {COLORS.text_primary};
                border-color: {COLORS.accent};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        title = QLabel("KUsage")
        title.setFont(_sys_font(16, QFont.Weight.Bold))
        layout.addWidget(title)

        version = QLabel(f"Version {__version__}")
        version.setStyleSheet(f"color: {COLORS.text_secondary};")
        layout.addWidget(version)

        description = QLabel(
            "KUsage is a KDE system tray app for watching Claude 5-hour and 7-day usage windows without keeping the browser open."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        details = QLabel(
            "It reads local Claude metadata, then fetches live usage from claude.ai using your configured web session."
        )
        details.setWordWrap(True)
        details.setStyleSheet(f"color: {COLORS.text_secondary};")
        layout.addWidget(details)

        session_text = _session_source_text(session_source)
        session_label = QLabel(f"Active session source: {session_text}")
        session_label.setWordWrap(True)
        session_label.setStyleSheet(f"color: {COLORS.text_secondary};")
        layout.addWidget(session_label)

        runtime = QLabel(
            f"Qt {QT_VERSION_STR} | PyQt {QtCore.PYQT_VERSION_STR}"
        )
        runtime.setStyleSheet(f"color: {COLORS.text_muted};")
        layout.addWidget(runtime)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


def _session_source_text(session_source: str) -> str:
    mapping = {
        "env-cookie-header": "environment cookie header",
        "env-session-key": "environment session key",
        "file-cookie-header": "saved cookie header",
        "file-session-key": "saved session key",
        "": "not configured",
    }
    return mapping.get(session_source, session_source.replace("-", " "))


# ---------------------------------------------------------------------------
# UsageProgressBar
# ---------------------------------------------------------------------------

class UsageProgressBar(QWidget):
    """Slim rounded progress bar with threshold-based coloring."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._percent: float | None = None
        self._color_key: str = "bar_green"
        self.setFixedHeight(8)
        self.setMinimumWidth(200)

    def set_percent(self, value: float | None) -> None:
        self._percent = value
        self.update()

    def set_color_key(self, key: str) -> None:
        self._color_key = key
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        radius = h / 2

        # Background track
        bg_path = QPainterPath()
        bg_path.addRoundedRect(0, 0, w, h, radius, radius)
        painter.fillPath(bg_path, QColor(COLORS.bar_bg))

        # Fill
        if self._percent is not None and self._percent > 0:
            fill_w = max(h, w * min(self._percent, 100.0) / 100.0)
            color = COLORS[self._color_key] if self._color_key else COLORS.bar_green
            fill_path = QPainterPath()
            fill_path.addRoundedRect(0, 0, fill_w, h, radius, radius)
            painter.fillPath(fill_path, QColor(color))

            # Subtle highlight on upper half for depth
            highlight = QColor(255, 255, 255, 18)
            hl_path = QPainterPath()
            hl_path.addRoundedRect(0, 0, fill_w, h / 2, radius, radius / 2)
            painter.fillPath(hl_path, highlight)

        painter.end()


# ---------------------------------------------------------------------------
# TimeRangeSelector
# ---------------------------------------------------------------------------

class TimeRangeSelector(QWidget):
    """Row of pill-toggle buttons for time range selection."""

    range_changed = pyqtSignal(str)

    RANGES = ["1h", "6h", "1d", "7d", "30d"]

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._selected = "6h"
        self._buttons: dict[str, QPushButton] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        for label in self.RANGES:
            btn = QPushButton(label)
            btn.setFixedHeight(26)
            btn.setMinimumWidth(40)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked, l=label: self._on_click(l))
            self._buttons[label] = btn
            layout.addWidget(btn)

        self._update_styles()

    @property
    def selected(self) -> str:
        return self._selected

    def _on_click(self, label: str) -> None:
        if label != self._selected:
            self._selected = label
            self._update_styles()
            self.range_changed.emit(label)

    def _update_styles(self) -> None:
        for label, btn in self._buttons.items():
            if label == self._selected:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {COLORS.accent};
                        color: {COLORS.accent_text};
                        border: none;
                        border-radius: 6px;
                        font-size: 11px;
                        font-weight: 600;
                        padding: 2px 6px;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: transparent;
                        color: {COLORS.text_secondary};
                        border: 1px solid {COLORS.border};
                        border-radius: 6px;
                        font-size: 11px;
                        padding: 2px 6px;
                    }}
                    QPushButton:hover {{
                        background-color: {COLORS.bg_hover};
                        color: {COLORS.text_primary};
                        border-color: {COLORS.accent};
                    }}
                """)


# ---------------------------------------------------------------------------
# HistoryChart
# ---------------------------------------------------------------------------

class HistoryChart(QWidget):
    """QPainter line chart showing 5h and 7d usage over time."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._data: list[UsageSnapshot] = []
        self.setMinimumHeight(140)
        self.setMinimumWidth(200)

    def set_data(self, snapshots: list[UsageSnapshot]) -> None:
        self._data = snapshots
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        margin_left = 32
        margin_right = 8
        margin_top = 12
        margin_bottom = 20
        chart_w = w - margin_left - margin_right
        chart_h = h - margin_top - margin_bottom

        if chart_w < 10 or chart_h < 10:
            painter.end()
            return

        # Grid lines at 0%, 25%, 50%, 75%, 100%
        grid_pen = QPen(QColor(COLORS.border_subtle))
        grid_pen.setWidth(1)
        painter.setPen(grid_pen)
        label_font = _sys_font(7)
        painter.setFont(label_font)

        for pct in (0, 25, 50, 75, 100):
            y = margin_top + chart_h - (pct / 100.0) * chart_h
            painter.drawLine(int(margin_left), int(y), int(w - margin_right), int(y))
            painter.setPen(QPen(QColor(COLORS.text_muted)))
            painter.drawText(0, int(y) - 6, margin_left - 4, 12,
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             f"{pct}%")
            painter.setPen(grid_pen)

        if not self._data:
            # "No data" message
            painter.setPen(QPen(QColor(COLORS.text_muted)))
            painter.setFont(_sys_font(9))
            painter.drawText(
                margin_left, margin_top, chart_w, chart_h,
                Qt.AlignmentFlag.AlignCenter, "No history data yet"
            )
            painter.end()
            return

        # Time range
        t_min = self._data[0].timestamp
        t_max = self._data[-1].timestamp
        t_span = (t_max - t_min).total_seconds()
        if t_span < 1:
            t_span = 1

        def x_for_time(t: datetime) -> float:
            frac = (t - t_min).total_seconds() / t_span
            return margin_left + frac * chart_w

        def y_for_pct(pct: float | None) -> float | None:
            if pct is None:
                return None
            return margin_top + chart_h - (pct / 100.0) * chart_h

        # Draw lines
        for series, color_key in [("pct_5h", "chart_5h"), ("pct_7d", "chart_7d")]:
            pen = QPen(QColor(COLORS[color_key]))
            pen.setWidth(2)
            painter.setPen(pen)

            prev_x = None
            prev_y = None
            for snap in self._data:
                val = getattr(snap, series)
                y = y_for_pct(val)
                x = x_for_time(snap.timestamp)
                if y is not None and prev_y is not None:
                    painter.drawLine(int(prev_x), int(prev_y), int(x), int(y))
                if y is not None:
                    prev_x = x
                    prev_y = y
                else:
                    prev_x = None
                    prev_y = None

        # X-axis time labels
        painter.setPen(QPen(QColor(COLORS.text_muted)))
        painter.setFont(_sys_font(7))
        n_labels = min(5, len(self._data))
        if n_labels >= 2:
            for i in range(n_labels):
                idx = int(i * (len(self._data) - 1) / (n_labels - 1))
                snap = self._data[idx]
                x = x_for_time(snap.timestamp)
                local_t = snap.timestamp.astimezone()
                if t_span > 86400:
                    label = local_t.strftime("%b %d")
                else:
                    label = local_t.strftime("%H:%M")
                painter.drawText(
                    int(x) - 24, h - margin_bottom + 4, 48, 14,
                    Qt.AlignmentFlag.AlignCenter, label
                )

        # Legend
        legend_y = margin_top
        legend_x = w - margin_right - 80
        for label, color_key in [("5h", "chart_5h"), ("7d", "chart_7d")]:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS[color_key]))
            painter.drawEllipse(int(legend_x), int(legend_y) + 2, 6, 6)
            painter.setPen(QPen(QColor(COLORS.text_secondary)))
            painter.setFont(_sys_font(7))
            painter.drawText(int(legend_x) + 10, int(legend_y) - 1, 30, 12,
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             label)
            legend_x += 36

        painter.end()


# ---------------------------------------------------------------------------
# DashboardPopup
# ---------------------------------------------------------------------------

class DashboardPopup(QWidget):
    """Main popup showing rate-limit windows, chart, and controls."""

    WIDTH = 340
    MAX_HEIGHT = 560

    refresh_requested = pyqtSignal()
    session_setup_requested = pyqtSignal()
    sign_out_requested = pyqtSignal()
    range_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)

        # Detect display server
        platform = QApplication.platformName()
        self._is_wayland = platform == "wayland"
        log.info("Platform: %s (wayland=%s)", platform, self._is_wayland)

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.BypassWindowManagerHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setFixedWidth(self.WIDTH + _SHADOW_MARGIN * 2)
        self.setMaximumHeight(self.MAX_HEIGHT + _SHADOW_MARGIN * 2)
        self.setStyleSheet(_css())

        # Opacity animation — skip on Wayland where setWindowOpacity is unsupported
        self._fade_enabled = not self._is_wayland
        if self._fade_enabled:
            self.setWindowOpacity(0.0)
            self._fade_anim = QPropertyAnimation(self, b"windowOpacity")
            self._fade_anim.setDuration(150)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:
            self._fade_anim = None

        # Drag state for moving the frameless window
        self._drag_pos: QPoint | None = None

        # Build static layout
        self._container = QWidget()
        self._container.setObjectName("popupContainer")
        self._apply_container_style()

        main = QVBoxLayout(self._container)
        main.setContentsMargins(16, 14, 16, 14)
        main.setSpacing(10)

        # Title row
        title_row = QWidget()
        title_row.setStyleSheet("background: transparent;")
        title_layout = QHBoxLayout(title_row)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(0)

        header = QLabel("Claude Usage")
        header.setFont(_sys_font(14, QFont.Weight.Bold))
        header.setStyleSheet(f"color: {COLORS.text_primary};")
        title_layout.addWidget(header)

        title_layout.addStretch()

        # Subtle status dot
        self._status_dot = QLabel("●")
        self._status_dot.setFont(_sys_font(8))
        self._status_dot.setStyleSheet(f"color: {COLORS.success};")
        title_layout.addWidget(self._status_dot)

        main.addWidget(title_row)

        self._session_label = QLabel("Session: not configured")
        self._session_label.setFont(_sys_font(8))
        self._session_label.setStyleSheet(f"color: {COLORS.danger};")
        main.addWidget(self._session_label)

        # 5-Hour Window section
        self._5h_section, self._5h_pct_label = self._make_window_section("5-Hour Window")
        main.addWidget(self._5h_section)
        self._5h_bar = UsageProgressBar()
        main.addWidget(self._5h_bar)
        self._5h_reset = QLabel("")
        self._5h_reset.setFont(_sys_font(9))
        self._5h_reset.setStyleSheet(f"color: {COLORS.text_secondary};")
        main.addWidget(self._5h_reset)

        # Spacer
        main.addSpacing(2)

        # 7-Day Window section
        self._7d_section, self._7d_pct_label = self._make_window_section("7-Day Window")
        main.addWidget(self._7d_section)
        self._7d_bar = UsageProgressBar()
        main.addWidget(self._7d_bar)
        self._7d_reset = QLabel("")
        self._7d_reset.setFont(_sys_font(9))
        self._7d_reset.setStyleSheet(f"color: {COLORS.text_secondary};")
        main.addWidget(self._7d_reset)

        # Divider
        main.addWidget(self._divider())

        # Time range selector
        self._range_selector = TimeRangeSelector()
        self._range_selector.range_changed.connect(self.range_changed.emit)
        main.addWidget(self._range_selector)

        # Chart
        self._chart = HistoryChart()
        main.addWidget(self._chart)

        # Updated label
        self._updated_label = QLabel("")
        self._updated_label.setFont(_sys_font(8))
        self._updated_label.setStyleSheet(f"color: {COLORS.text_muted};")
        main.addWidget(self._updated_label)

        # Error label (hidden by default)
        self._error_label = QLabel("")
        self._error_label.setFont(_sys_font(8))
        self._error_label.setStyleSheet(f"color: {COLORS.danger};")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        main.addWidget(self._error_label)

        # Divider
        main.addWidget(self._divider())

        # Button row
        btn_row = QWidget()
        btn_row.setStyleSheet("background: transparent;")
        btn_layout = QHBoxLayout(btn_row)
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(8)

        for label, signal in [
            ("Refresh", self.refresh_requested),
            ("Set Session", self.session_setup_requested),
            ("Clear Saved Session", self.sign_out_requested),
        ]:
            btn = self._make_button(label)
            btn.clicked.connect(signal.emit)
            btn_layout.addWidget(btn)
            if label == "Clear Saved Session":
                self._clear_session_button = btn

        quit_btn = self._make_button("Quit", danger=True)
        quit_btn.clicked.connect(lambda: QApplication.quit())
        btn_layout.addWidget(quit_btn)

        main.addWidget(btn_row)

        # Launch at Login checkbox
        self._autostart_cb = QCheckBox("Launch at Login")
        self._autostart_cb.setFont(_sys_font(9))
        self._autostart_cb.setStyleSheet(f"""
            QCheckBox {{
                color: {COLORS.text_secondary};
                spacing: 6px;
                background: transparent;
            }}
            QCheckBox::indicator {{
                width: 14px;
                height: 14px;
                border: 1px solid {COLORS.border};
                border-radius: 3px;
                background: {COLORS.bg_secondary};
            }}
            QCheckBox::indicator:hover {{
                border-color: {COLORS.accent};
            }}
            QCheckBox::indicator:checked {{
                background: {COLORS.accent};
                border-color: {COLORS.accent};
            }}
        """)
        self._autostart_cb.setChecked(is_autostart_enabled())
        self._autostart_cb.toggled.connect(set_autostart)
        main.addWidget(self._autostart_cb)

        # Outer layout — adds margin for drop shadow
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW_MARGIN, _SHADOW_MARGIN, _SHADOW_MARGIN, _SHADOW_MARGIN)
        outer.addWidget(self._container)

        # 1-second timer for countdown updates
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._update_countdowns)

        self._state: UsageState | None = None

    @property
    def selected_range(self) -> str:
        return self._range_selector.selected

    def _apply_container_style(self) -> None:
        """Apply Breeze-style container with slight transparency and shadow."""
        bg = QColor(COLORS.bg_primary)
        self._container.setStyleSheet(
            f"#popupContainer {{"
            f"  background-color: rgba({bg.red()}, {bg.green()}, {bg.blue()}, 242);"
            f"  border: 1px solid {COLORS.border};"
            f"  border-radius: 10px;"
            f"}}"
        )
        # Drop shadow
        shadow = QGraphicsDropShadowEffect(self._container)
        shadow.setBlurRadius(_SHADOW_RADIUS)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(COLORS.shadow))
        self._container.setGraphicsEffect(shadow)

    def _make_window_section(self, title: str) -> tuple[QWidget, QLabel]:
        """Create a window section header with accent left-border."""
        section = QWidget()
        section.setStyleSheet(
            f"background: transparent;"
            f"border-left: 3px solid {COLORS.accent};"
            f"padding-left: 8px;"
        )
        h = QHBoxLayout(section)
        h.setContentsMargins(8, 2, 0, 2)
        h.setSpacing(0)

        lbl = QLabel(title)
        lbl.setFont(_sys_font(10, QFont.Weight.DemiBold))
        lbl.setStyleSheet(f"color: {COLORS.text_primary}; border: none;")

        pct = QLabel("")
        pct.setFont(_sys_font(13, QFont.Weight.Bold))
        pct.setAlignment(Qt.AlignmentFlag.AlignRight)
        pct.setStyleSheet("border: none;")

        h.addWidget(lbl)
        h.addStretch()
        h.addWidget(pct)
        return section, pct

    def _make_button(self, text: str, danger: bool = False) -> QPushButton:
        """Create a Breeze-styled button."""
        btn = QPushButton(text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hover_bg = COLORS.danger if danger else COLORS.bg_hover
        hover_fg = COLORS.accent_text if danger else COLORS.text_primary
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {COLORS.bg_elevated};
                color: {COLORS.text_secondary};
                border: 1px solid {COLORS.border};
                border-radius: 6px;
                padding: 5px 14px;
                font-size: 11px;
            }}
            QPushButton:hover {{
                background-color: {hover_bg};
                color: {hover_fg};
                border-color: {hover_bg};
            }}
        """)
        return btn

    def _divider(self) -> QWidget:
        d = QWidget()
        d.setFixedHeight(1)
        d.setStyleSheet(f"background-color: {COLORS.border_subtle};")
        return d

    def _update_window_ui(
        self,
        window: RateLimitWindow | None,
        pct_label: QLabel,
        bar: UsageProgressBar,
        reset_label: QLabel,
    ) -> None:
        if window is None or window.percent_used is None:
            pct_label.setText("--")
            pct_label.setStyleSheet(f"color: {COLORS.text_muted}; border: none;")
            bar.set_percent(None)
            bar.set_color_key("border_subtle")
            reset_label.setText("")
            return

        pct = window.percent_used
        color_key = window.bar_color_key
        color = COLORS[color_key]

        pct_label.setText(f"{pct:.0f}%")
        pct_label.setStyleSheet(f"color: {color}; border: none;")
        bar.set_percent(pct)
        bar.set_color_key(color_key)

        countdown = window.reset_countdown
        if countdown:
            reset_label.setText(f"Resets {countdown}")
        else:
            reset_label.setText("")

    def _update_session_label(self, session_source: str) -> None:
        if session_source == "env-cookie-header":
            text = "Session: environment cookie header"
            color = COLORS.accent
        elif session_source == "env-session-key":
            text = "Session: environment session key"
            color = COLORS.accent
        elif session_source == "file-cookie-header":
            text = "Session: saved cookie header"
            color = COLORS.success
        elif session_source == "file-session-key":
            text = "Session: saved session key"
            color = COLORS.success
        else:
            text = "Session: not configured"
            color = COLORS.danger

        self._session_label.setText(text)
        self._session_label.setStyleSheet(f"color: {color};")

    def set_saved_session_available(self, available: bool) -> None:
        self._clear_session_button.setEnabled(available)

    def set_state(self, state: UsageState) -> None:
        self._state = state
        self._update_session_label(state.session_source)
        self._update_window_ui(state.window_5h, self._5h_pct_label, self._5h_bar, self._5h_reset)
        self._update_window_ui(state.window_7d, self._7d_pct_label, self._7d_bar, self._7d_reset)

        if state.last_fetched:
            self._updated_label.setText(self._format_updated(state.last_fetched))
        else:
            self._updated_label.setText("")

        if state.last_error:
            self._error_label.setText(state.last_error)
            self._error_label.setVisible(True)
            self._status_dot.setStyleSheet(f"color: {COLORS.danger};")
        else:
            self._error_label.setVisible(False)
            self._status_dot.setStyleSheet(f"color: {COLORS.success};")

        self._autostart_cb.setChecked(is_autostart_enabled())

    def set_history(self, snapshots: list[UsageSnapshot]) -> None:
        self._chart.set_data(snapshots)

    def _update_countdowns(self) -> None:
        if self._state is None:
            return
        # Re-render countdown text only
        if self._state.window_5h and self._state.window_5h.resets_at:
            self._5h_reset.setText(f"Resets {self._state.window_5h.reset_countdown}")
        if self._state.window_7d and self._state.window_7d.resets_at:
            self._7d_reset.setText(f"Resets {self._state.window_7d.reset_countdown}")
        if self._state.last_fetched:
            self._updated_label.setText(self._format_updated(self._state.last_fetched))

    @staticmethod
    def _format_updated(dt: datetime) -> str:
        delta = datetime.now(timezone.utc) - dt
        secs = int(delta.total_seconds())
        if secs < 60:
            return f"Updated {secs}s ago"
        mins = secs // 60
        secs_rem = secs % 60
        return f"Updated {mins}m {secs_rem}s ago"

    # -------------------------------------------------------------------
    # Positioning — anchor popup to the tray icon geometry
    # -------------------------------------------------------------------

    def show_at_tray(self, tray_rect: QRect) -> None:
        """Position the popup anchored to *tray_rect* (the tray icon geometry).

        Default: popup appears above the icon, horizontally centred on it.
        Falls back to bottom-right of the available screen when the tray
        geometry is unavailable (common on Wayland).
        """
        self.adjustSize()

        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        popup_w = self.width()
        popup_h = self.sizeHint().height()

        # Some DEs (especially on Wayland) return a null/zero tray rect.
        tray_valid = tray_rect.width() > 0 and tray_rect.height() > 0

        if tray_valid:
            # Horizontal: centre on the tray icon, clamp to screen
            x = tray_rect.center().x() - popup_w // 2
            if avail:
                x = max(avail.left() + 4, min(x, avail.right() - popup_w - 4))

            # Vertical: prefer above the tray icon
            above_y = tray_rect.top() - popup_h - _TRAY_GAP
            below_y = tray_rect.bottom() + _TRAY_GAP

            if avail:
                if above_y >= avail.top():
                    y = above_y
                else:
                    y = below_y
                y = max(avail.top() + 4, min(y, avail.bottom() - popup_h - 4))
            else:
                y = above_y
        elif avail:
            # Fallback: bottom-right corner, just above where the panel
            # typically sits (i.e. bottom of available geometry).
            x = avail.right() - popup_w - 8
            y = avail.bottom() - popup_h - 8
        else:
            x = 100
            y = 100

        log.info(
            "show_at_tray: tray_rect=%s valid=%s avail=%s popup=%dx%d -> move(%d, %d)",
            tray_rect, tray_valid,
            avail, popup_w, popup_h, x, y,
        )

        self.move(x, y)
        self.show()
        self.activateWindow()
        self.raise_()

        log.info("show_at_tray: actual pos after show = %s", self.pos())

        if self._fade_anim:
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
        self._countdown_timer.start()

    # --- dragging support for the frameless window ---
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.windowHandle()
            if window:
                # startSystemMove asks the compositor to handle the drag —
                # works on both Wayland and X11.
                log.debug("Starting system move")
                window.startSystemMove()
                event.accept()
                return
            # Fallback: manual drag (X11 only)
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def focusOutEvent(self, event):
        self.hide()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self._countdown_timer.stop()
        super().hideEvent(event)

    def toggle_at_tray(self, tray_rect: QRect) -> None:
        """Toggle visibility, positioning relative to the tray icon."""
        if self.isVisible():
            self.hide()
        else:
            self.show_at_tray(tray_rect)
