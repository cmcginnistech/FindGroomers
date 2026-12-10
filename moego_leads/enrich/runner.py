"""Fill missing public contact fields from a business's own site or a search API."""

from __future__ import annotations

import logging
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import object_session
from sqlmodel import select

from moego_leads.config import Config
from moego_leads.db import dumps, finish_run, is_fresh, loads, session_scope, start_run, utcnow
from moego_leads.enrich.hunter import hunter_generic_emails
from moego_leads.enrich.search import search_public_presence
from moego_leads.enrich.website import fetch_site_contacts
from moego_leads.extract.contacts import prefer_generic_email
from moego_leads.extract.profile import clean_website
from moego_leads.extract.runner import _replace_source_contacts
from moego_leads.models import Business, Contact
from moego_leads.polite import DomainStopped, RateLimiter, RobotsCache

logger = logging.getLogger(__name__)


def enrich(config: Config, limit: int = 0, force: bool = False) -> dict:
    settings = config.section("enrich")
    days = int(settings.get("skip_if_checked_within_days") or 14)
    politeness = config.section("politeness")
    limiter = RateLimiter(
        min_interval=float(politeness.get("min_interval_seconds") or 2.5),
        jitter=float(politeness.get("jitter_seconds") or 1),
        max_consecutive_blocks=int(politeness.get("stop_after_consecutive_blocks") or 3),
        backoff_base=float(politeness.get("backoff_base_seconds") or 2),
    )
    retries = int(politeness.get("max_retries") or 2)
    stats = {"checked": 0, "skipped_fresh": 0, "websites_found": 0, "emails_found": 0, "embeds": 0}
    timeout = float(settings.get("request_timeout_seconds") or 20)
    with session_scope(config) as session:
        run = start_run(session, "enrich")
        rows = list(session.exec(select(Business).where(Business.booking_active == True)).all())  # noqa: E712
        with httpx.Client(headers={"User-Agent": config.user_agent}, timeout=timeout, follow_redirects=True) as client:
            robots = RobotsCache(
                client,
                limiter,
                config.user_agent,
                enabled=bool(settings.get("respect_robots", True)),
            )
            checked = 0
            for row in rows:
                if limit > 0 and checked >= limit:
                    break
                if not force and is_fresh(row.enriched_at, days):
                    stats["skipped_fresh"] += 1
                    continue
                try:
                    changed = _enrich_one(config, client, limiter, robots, row, retries)
                except DomainStopped as exc:
                    logger.error("%s", exc)
                    stats["stopped"] = exc.domain
                    break
                checked += 1
                stats["checked"] += 1
                stats["websites_found"] += int(changed.get("website", False))
                stats["emails_found"] += int(changed.get("email", False))
                stats["embeds"] += int(changed.get("embed", False))
                row.enriched_at = utcnow()
                row.updated_at = utcnow()
                session.add(row)
                session.commit()
        finish_run(session, run, stats)
    logger.info(
        "Enrich finished: %s checked, %s new emails, %s websites",
        stats["checked"],
        stats["emails_found"],
        stats["websites_found"],
    )
    return stats


def _enrich_one(config, client, limiter, robots, row: Business, retries: int) -> dict:
    changed = {"website": False, "email": False, "embed": False}
    website = clean_website(row.website)
    if not website:
        found = search_public_presence(config, client, limiter, row.business_name, row.city)
        if found["website"]:
            website = clean_website(found["website"])
            row.website = website
            row.match_confidence = found["confidence"]
            changed["website"] = True
        elif found["confidence"]:
            row.match_confidence = found["confidence"]
        _fill_social(row, found["social"])
        if found["website"] or found["social"]:
            session = object_session(row)
            if session is not None and row.id is not None:
                _replace_source_contacts(session, row.id, "search", _social_contacts(row.id, found))
    if website:
        site = fetch_site_contacts(client, limiter, robots, website, max_retries=retries)
        if site["uses_moego_embed"]:
            row.uses_moego_embed = True
            row.custom_domain = urlparse(website).netloc.lower().removeprefix("www.")
            changed["embed"] = True
        _fill_social(row, site["social"])
        extra_phones = [phone for phone in site["phones"] if phone not in _phones(row)]
        if extra_phones:
            phones = _phones(row) + extra_phones
            row.phones_json = dumps(phones)
            if not row.phone:
                row.phone = phones[0]
        if not row.email:
            choice = prefer_generic_email(site["generic_emails"] or site["emails"])
            # Displayed personal addresses are kept when no generic one is on the page.
            # Hunter below will not add guessed personal addresses.
            if choice:
                row.email = choice
                changed["email"] = True
        if row.id is not None:
            session = object_session(row)
            if session is not None:
                _replace_source_contacts(session, row.id, "website", _website_contacts(row.id, site))
                if config.hunter_key and config.section("enrich").get("hunter_enabled", True) and not row.email:
                    domain = urlparse(website).netloc.lower().removeprefix("www.")
                    hunter_rows = hunter_generic_emails(
                        client, limiter, domain, config.hunter_key, max_retries=retries
                    )
                    if hunter_rows:
                        row.email = prefer_generic_email([item["value"] for item in hunter_rows])
                        changed["email"] = bool(row.email)
                        _replace_source_contacts(session, row.id, "hunter", _hunter_contacts(row.id, hunter_rows))
    return changed


def _phones(row: Business) -> list[str]:
    phones = [str(item) for item in loads(row.phones_json, [])]
    if row.phone and row.phone not in phones:
        phones.insert(0, row.phone)
    return phones


def _fill_social(row: Business, social: dict) -> None:
    for kind in ("instagram", "facebook", "tiktok", "yelp"):
        if social.get(kind) and not getattr(row, kind):
            setattr(row, kind, social[kind])
    if social.get("google") and not row.google_url:
        row.google_url = social["google"]


def _social_contacts(business_id: int, found: dict) -> list[Contact]:
    rows = []
    if found.get("website"):
        rows.append(
            Contact(
                business_id=business_id,
                kind="website",
                value=found["website"],
                source="search",
                confidence=found.get("confidence") or "",
            )
        )
    for kind, value in (found.get("social") or {}).items():
        rows.append(
            Contact(
                business_id=business_id,
                kind=kind,
                value=value,
                source="search",
                confidence=found.get("confidence") or "",
            )
        )
    return rows


def _website_contacts(business_id: int, site: dict) -> list[Contact]:
    rows = []
    for email in site["emails"]:
        rows.append(
            Contact(
                business_id=business_id,
                kind="email",
                value=email,
                source="website",
                is_generic=email in site["generic_emails"],
                confidence="displayed",
            )
        )
    for phone in site["phones"]:
        rows.append(
            Contact(
                business_id=business_id,
                kind="phone",
                value=phone,
                source="website",
                confidence="displayed",
            )
        )
    return rows


def _hunter_contacts(business_id: int, rows: list[dict]) -> list[Contact]:
    return [
        Contact(
            business_id=business_id,
            kind="email",
            value=item["value"],
            source="hunter",
            confidence=item.get("confidence") or "",
            is_generic=True,
        )
        for item in rows
    ]
