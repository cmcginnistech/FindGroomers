"""Run the lead pipeline and decide when a public app may start it."""

from __future__ import annotations

import os

from moego_leads.browser import ensure_chromium
from moego_leads.config import Config
from moego_leads.discover.runner import discover as discover_leads
from moego_leads.enrich.runner import enrich as enrich_leads
from moego_leads.export.writers import export_leads
from moego_leads.extract.runner import extract as extract_leads
from moego_leads.logging_setup import setup_logging
from moego_leads.score.runner import score as score_leads
from moego_leads.verify.runner import verify as verify_leads


def capture_block_reason(supplied: str, configured: str, on_cloud: bool) -> str | None:
    """Return why capture must not start, or None when it may.

    A public hosted app always requires a password. Locally, a password is
    required only when one is configured.
    """
    secret = configured.strip()
    if on_cloud and not secret:
        return (
            "This public app will not capture leads until you set CAPTURE_PASSWORD "
            "in the app's Secrets."
        )
    if secret and supplied != secret:
        return "Enter the capture password to run this."
    return None


def configured_capture_password() -> str:
    env = (os.environ.get("CAPTURE_PASSWORD") or "").strip()
    if env:
        return env
    try:
        import streamlit as st

        return str(st.secrets.get("CAPTURE_PASSWORD", "")).strip()
    except Exception:
        return ""


def capture_leads(
    config: Config,
    states: list[str],
    sources: list[str],
    limit: int,
    force: bool,
) -> list[tuple[str, dict]]:
    """Discover, open booking pages, extract, enrich, score, and export."""
    setup_logging()
    stages: list[tuple[str, dict]] = []
    stages.append(("discover", discover_leads(config, states, sources)))
    ensure_chromium()
    stages.append(("verify", verify_leads(config, limit=limit, force=force)))
    stages.append(("extract", extract_leads(config, limit=0)))
    stages.append(("enrich", enrich_leads(config, limit=0, force=force)))
    stages.append(("score", score_leads(config)))
    stages.append(("export", export_leads(config, ["csv", "xlsx"])))
    return stages
