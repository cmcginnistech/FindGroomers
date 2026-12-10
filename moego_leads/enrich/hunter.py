"""Optional Hunter.io domain search. Generic addresses only; nothing is guessed."""

from __future__ import annotations

import logging

import httpx

from moego_leads.extract.contacts import is_generic_email
from moego_leads.polite import RateLimiter, polite_get

logger = logging.getLogger(__name__)


def hunter_generic_emails(
    client: httpx.Client,
    limiter: RateLimiter,
    domain: str,
    api_key: str,
    *,
    max_retries: int,
) -> list[dict]:
    if not api_key or not domain:
        return []
    url = f"https://api.hunter.io/v2/domain-search?domain={domain}&api_key={api_key}&limit=10"
    response = polite_get(client, limiter, url, max_retries=max_retries)
    if response is None or response.status_code != 200:
        logger.info("Hunter lookup skipped for %s", domain)
        return []
    payload = response.json()
    rows = ((payload.get("data") or {}).get("emails")) or []
    found: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = str(row.get("value") or "").strip().lower()
        if not value:
            continue
        generic = row.get("type") == "generic" or is_generic_email(value)
        if not generic:
            continue
        found.append(
            {
                "value": value,
                "confidence": str(row.get("confidence") or ""),
                "is_generic": True,
            }
        )
    return found
