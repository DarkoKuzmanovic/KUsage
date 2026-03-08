"""Entry point for KUsage — ``python -m kusage`` or ``kusage`` CLI."""

import logging
import sys

from PyQt6.QtWidgets import QApplication

from kusage.app import KUsageTray


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(name)-20s  %(levelname)-7s  %(message)s",
        datefmt="%H:%M:%S",
    )

    app = QApplication(sys.argv)
    app.setApplicationName("KUsage")
    app.setDesktopFileName("kusage")
    app.setQuitOnLastWindowClosed(False)  # keep running in tray

    tray = KUsageTray(app)  # noqa: F841 — prevent GC
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
