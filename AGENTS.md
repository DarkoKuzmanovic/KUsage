# KUsage

KDE system tray app for Claude usage monitoring, built with Python and PyQt6.

## Commands

- `pip install -e .` - Install in editable mode
- `kusage` - Start tray app
- `python -m kusage` - Start tray app (module entry)

## Architecture

- `src/kusage/parser.py` - Data collection and aggregation from Claude local logs and optional claude.ai plan usage
- `src/kusage/models.py` - Dataclasses for token, session, daily, and summary structures
- `src/kusage/dashboard.py` - Popup dashboard UI and rendering helpers
- `src/kusage/app.py` - System tray controller, timer refresh, tooltip/menu behavior
- `src/kusage/config.py` - Paths, constants, refresh interval, model pricing

## Conventions

- Keep parsing logic in `parser.py`; keep UI formatting in `dashboard.py`
- Favor dataclass-based transfer objects in `models.py`
- Keep refresh behavior resilient: parse failures should not crash tray app

## Lessons Learned

### 2026-02-28: claude.ai plan usage needs explicit session data

**Problem:** Local Claude Code JSONL logs do not contain claude.ai plan session usage percent/reset values.
**Root cause:** Web plan limits are account-session data, separate from local code token logs.
**Solution:** Added optional cookie-based claude.ai fetch path with local metadata fallback.
**Prevention:** Treat local log metrics and web account plan metrics as separate data sources.
