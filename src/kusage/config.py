"""Configuration: paths, constants, and dynamic theming."""

from pathlib import Path

# Claude Code data directory
CLAUDE_DIR = Path.home() / ".claude"

# Claude app state files
CLAUDE_STATE_PATH = Path.home() / ".claude.json"
CLAUDE_CREDENTIALS_PATH = CLAUDE_DIR / ".credentials.json"

# Optional claude.ai web session configuration
KUSAGE_CLAUDE_SESSION_KEY_ENV = "KUSAGE_CLAUDE_SESSION_KEY"
KUSAGE_CLAUDE_COOKIE_HEADER_ENV = "KUSAGE_CLAUDE_COOKIE_HEADER"
KUSAGE_CLAUDE_CF_CLEARANCE_ENV = "KUSAGE_CLAUDE_CF_CLEARANCE"
KUSAGE_COOKIE_HEADER_FILE = Path.home() / ".config" / "kusage" / "claude_cookie_header"
KUSAGE_SESSION_KEY_FILE = Path.home() / ".config" / "kusage" / "claude_session_key"

# Refresh interval (milliseconds)
REFRESH_INTERVAL_MS = 60_000  # 1 minute

# History database
HISTORY_DB_PATH = Path.home() / ".local" / "share" / "kusage" / "history.db"
SNAPSHOT_INTERVAL_S = 60  # minimum seconds between snapshots

# Autostart desktop file
AUTOSTART_DESKTOP_PATH = Path.home() / ".config" / "autostart" / "kusage.desktop"


# ---------------------------------------------------------------------------
# Dynamic theme colors — reads from the live Qt6 QPalette
# ---------------------------------------------------------------------------

class ThemeColors:
    """Provides semantic color accessors that resolve from the system QPalette.

    All properties return hex strings (e.g. '#2a2e32').  Colors update
    automatically when the system theme changes — just re-read the property.
    """

    # Breeze Dark fallbacks (used if QPalette is unavailable)
    _FALLBACK = {
        "bg_primary": "#2a2e32",
        "bg_secondary": "#1b1e20",
        "bg_elevated": "#31363b",
        "bg_hover": "#40464c",
        "border": "#363b40",
        "border_subtle": "#25292c",
        "text_primary": "#fcfcfc",
        "text_secondary": "#a1a9b1",
        "text_muted": "#6e7173",
        "accent": "#3daee9",
        "accent_text": "#ffffff",
        "success": "#27ae60",
        "warning": "#f67400",
        "danger": "#da4453",
        "chart_5h": "#3daee9",
        "chart_7d": "#f67400",
        "bar_green": "#27ae60",
        "bar_orange": "#f67400",
        "bar_red": "#da4453",
        "bar_bg": "#25292c",
        "shadow": "#121415",
    }

    @staticmethod
    def _palette():
        """Return the current application palette, or None."""
        try:
            from PyQt6.QtWidgets import QApplication
            app = QApplication.instance()
            return app.palette() if app else None
        except Exception:
            return None

    @staticmethod
    def _hex(color) -> str:
        return color.name()

    def _get(self, fallback_key: str, palette_getter=None) -> str:
        if palette_getter:
            pal = self._palette()
            if pal:
                try:
                    return self._hex(palette_getter(pal))
                except Exception:
                    pass
        return self._FALLBACK[fallback_key]

    # -- Background & surface --
    @property
    def bg_primary(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("bg_primary", lambda p: p.color(QPalette.ColorRole.Window))

    @property
    def bg_secondary(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("bg_secondary", lambda p: p.color(QPalette.ColorRole.Base))

    @property
    def bg_elevated(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("bg_elevated", lambda p: p.color(QPalette.ColorRole.Button))

    @property
    def bg_hover(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("bg_hover", lambda p: p.color(QPalette.ColorRole.Light))

    # -- Borders --
    @property
    def border(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("border", lambda p: p.color(QPalette.ColorRole.Midlight))

    @property
    def border_subtle(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("border_subtle", lambda p: p.color(QPalette.ColorRole.Mid))

    # -- Text --
    @property
    def text_primary(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("text_primary", lambda p: p.color(QPalette.ColorRole.WindowText))

    @property
    def text_secondary(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("text_secondary", lambda p: p.color(QPalette.ColorRole.PlaceholderText))

    @property
    def text_muted(self) -> str:
        """Dimmer than secondary — used for timestamps, axis labels."""
        from PyQt6.QtGui import QPalette
        return self._get("text_muted", lambda p: p.color(QPalette.ColorRole.Dark))

    # -- Accent --
    @property
    def accent(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("accent", lambda p: p.color(QPalette.ColorRole.Highlight))

    @property
    def accent_text(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("accent_text", lambda p: p.color(QPalette.ColorRole.HighlightedText))

    # -- Semantic status --
    @property
    def success(self) -> str:
        return self._FALLBACK["success"]

    @property
    def warning(self) -> str:
        return self._FALLBACK["warning"]

    @property
    def danger(self) -> str:
        return self._FALLBACK["danger"]

    # -- Chart --
    @property
    def chart_5h(self) -> str:
        return self.accent  # follow system accent for the 5h line

    @property
    def chart_7d(self) -> str:
        return self._FALLBACK["chart_7d"]

    # -- Progress bar --
    @property
    def bar_green(self) -> str:
        return self._FALLBACK["bar_green"]

    @property
    def bar_orange(self) -> str:
        return self._FALLBACK["bar_orange"]

    @property
    def bar_red(self) -> str:
        return self._FALLBACK["bar_red"]

    @property
    def bar_bg(self) -> str:
        return self.border_subtle

    # -- Shadow --
    @property
    def shadow(self) -> str:
        from PyQt6.QtGui import QPalette
        return self._get("shadow", lambda p: p.color(QPalette.ColorRole.Shadow))

    # -- Dict-like access for backward compat with COLORS['key'] --
    def __getitem__(self, key: str) -> str:
        try:
            return getattr(self, key)
        except AttributeError:
            raise KeyError(key)

    def get(self, key: str, default: str | None = None) -> str:
        try:
            return self[key]
        except KeyError:
            return default if default is not None else ""


# Singleton instance — replaces the old COLORS dict
COLORS = ThemeColors()
