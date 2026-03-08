# KUsage

KUsage is a PyQt6 system tray app for KDE Plasma that shows your current Claude usage windows directly in the panel. It focuses on live 5-hour and 7-day utilization, reset countdowns, and a small local history view so you can see rate-limit pressure without opening the browser.

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![KDE Plasma 6](https://img.shields.io/badge/KDE%20Plasma-6.x-1d99f3)](https://kde.org/plasma-desktop/)
[![PyQt6](https://img.shields.io/badge/PyQt6-6.6%2B-green)](https://riverbankcomputing.com/software/pyqt/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

## About

KUsage is built for Linux desktops that already use Claude and want a lightweight desktop indicator instead of repeatedly checking the usage page in the browser. It reads local Claude account metadata from Claude's local state files, fetches live usage data from `claude.ai` with your existing web session, and stores a small local snapshot history for charts.

No API key is required. KUsage talks directly to `claude.ai` using your existing session cookie.

## Features

- Live tray icon with separate 5-hour and 7-day utilization bars
- Popup dashboard with current percentages and reset countdowns
- Local history chart with `1h`, `6h`, `1d`, `7d`, and `30d` ranges
- Browser-agnostic in-app session setup, plus environment-variable and local-file fallbacks
- Dashboard indicator showing whether the active session comes from env vars or saved local files
- Right-click tray menu actions for refresh, session management, and About
- Launch-at-login toggle and clear-saved-session action from the dashboard
- Local fallback for plan metadata when live usage cannot be fetched

## Requirements

- Linux
- Python 3.12 or newer
- PyQt6 6.6 or newer
- KDE Plasma 6.x recommended, or another desktop environment with tray support
- A valid Claude web session provided manually from any browser

## Installation

Clone the repository, create a virtual environment, and install the project in editable mode:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Usage

Start the tray app with either entry point:

```bash
kusage
# or
python -m kusage
```

The tray app behavior is straightforward:

- Hover the tray icon to see the current 5-hour and 7-day percentages
- Left-click or middle-click the tray icon to open the dashboard
- Right-click the tray icon to refresh, set session, clear saved session, open About, or quit
- Use the dashboard to refresh, set or clear the saved session, quit, or enable launch at login

If KUsage has a valid session configured, live usage should appear on first launch. If not, configure a session manually with one of the options below.

For first-time GitHub visitors: source install is the primary path today. Tagged GitHub releases can publish a Linux binary artifact automatically.

## Configuration

KUsage uses a browser-agnostic session flow. Export the Claude session values from any browser where you are signed in, then provide them through one of the options below.

### Option 1: Use the in-app session dialog

Open the dashboard, click `Set Session`, and paste either:

- a full Cookie header such as `sessionKey=...; cf_clearance=...`
- a session key, plus `cf_clearance` if your session requires it

The dialog also includes a short devtools hint for finding `sessionKey` and `cf_clearance` in browser cookie storage.

KUsage stores the result locally in `~/.config/kusage/claude_cookie_header` or `~/.config/kusage/claude_session_key`.

### Option 2: Provide the full cookie header in an environment variable

```bash
export KUSAGE_CLAUDE_COOKIE_HEADER='sessionKey=...; cf_clearance=...'
kusage
```

### Option 3: Provide the session key in an environment variable

```bash
export KUSAGE_CLAUDE_SESSION_KEY='your-sessionKey-cookie-value'
kusage
```

If needed, provide `cf_clearance` separately:

```bash
export KUSAGE_CLAUDE_SESSION_KEY='your-sessionKey-cookie-value'
export KUSAGE_CLAUDE_CF_CLEARANCE='your-cf_clearance-cookie-value'
kusage
```

### Option 4: Store the full cookie header in a local file

```bash
mkdir -p ~/.config/kusage
printf '%s' 'sessionKey=...; cf_clearance=...' > ~/.config/kusage/claude_cookie_header
kusage
```

### Option 5: Store the session key in a local file

```bash
mkdir -p ~/.config/kusage
printf '%s' 'your-sessionKey-cookie-value' > ~/.config/kusage/claude_session_key
kusage
```

## How It Works

KUsage combines a few local and remote data sources:

- `~/.claude.json` and `~/.claude/.credentials.json` for local plan metadata, organization context, and local OAuth state
- `claude.ai` account and organization endpoints for live 5-hour and 7-day usage windows
- `~/.local/share/kusage/history.db` for local snapshot storage used by the chart

The app does not use a separate backend service. All live requests go directly from your machine to `claude.ai`.

At the moment, the local Claude state files do not provide the live 5-hour and 7-day percentages directly. KUsage still needs an authenticated Claude web session to read those usage windows.

## Project Layout

- `src/kusage/app.py` contains the tray controller and refresh loop
- `src/kusage/dashboard.py` contains the popup UI, chart, and launch-at-login controls
- `src/kusage/parser.py` handles session discovery and usage fetching
- `src/kusage/history.py` stores local snapshots in SQLite
- `src/kusage/config.py` defines paths, refresh intervals, and session-related constants

## Development

For local development:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
python -m kusage
```

There is also a convenience wrapper for local virtualenv use:

```bash
./run.sh
```

## Packaging

The repository includes a PyInstaller spec file for creating a standalone build:

```bash
pip install pyinstaller
pyinstaller kusage.spec
```

PyInstaller will place the built executable under `dist/`.

## Releases

The repository can publish Linux binary releases through GitHub Actions.

- Push a version tag such as `v0.2.0`
- The release workflow builds the PyInstaller Linux binary
- The workflow uploads a tarball and checksum to the GitHub Release

At this stage the automated release flow is intentionally Linux-only, which matches the current desktop target and keeps maintenance low.

## Notes

- Live usage depends on undocumented Claude web endpoints and may need updates if those responses change.
- KUsage no longer reads browser cookie databases directly. Session setup is manual but browser-agnostic.
- Local Claude state files are useful for plan and organization metadata, but they are not currently sufficient on their own to fetch live usage windows.
- Without a valid session cookie, the app still opens, but live usage percentages will not be available.

## Contributing

Issues and pull requests are welcome.

When contributing, keep the change set focused and keep documentation aligned with the shipped behavior. In particular:

- keep parsing and session-fetch logic in `src/kusage/parser.py`
- keep UI rendering and popup behavior in `src/kusage/dashboard.py`
- describe how you verified changes locally, since the project does not currently include an automated test suite

## License

KUsage is licensed under the MIT License. See [LICENSE](LICENSE) for details.
