"""Playwright Chromium setup for local runs and Streamlit Community Cloud."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def on_streamlit_cloud() -> bool:
    """Community Cloud mounts the repo at /mount/src."""
    return Path("/mount/src").exists()


def chromium_launch_args() -> list[str]:
    """Flags Chromium needs inside a container."""
    args = ["--disable-dev-shm-usage"]
    if on_streamlit_cloud() or Path("/.dockerenv").exists():
        args.append("--no-sandbox")
    return args


def ensure_chromium() -> None:
    """Download Playwright's Chromium if this machine does not have it yet."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        executable = Path(playwright.chromium.executable_path)
        if executable.exists():
            return
    logger.info("Installing Chromium for Playwright")
    subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        check=True,
    )
