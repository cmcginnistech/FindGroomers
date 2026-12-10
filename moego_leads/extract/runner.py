"""Turn saved booking snapshots into business rows."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from sqlmodel import select

from moego_leads.config import Config
from moego_leads.db import dumps, finish_run, session_scope, start_run, utcnow
from moego_leads.extract.contacts import is_generic_email
from moego_leads.extract.profile import parse_bundle
from moego_leads.models import Business, Candidate, Contact, RawSnapshot

logger = logging.getLogger(__name__)

TEXT_FIELDS = (
    "business_name",
    "slug",
    "booking_url",
    "business_type",
    "phone",
    "email",
    "address",
    "city",
    "state",
    "zip",
    "service_area",
    "website",
    "instagram",
    "facebook",
    "tiktok",
    "yelp",
    "google_url",
    "hours",
    "deposit_policy",
    "description",
    "og_image",
)


def extract(config: Config, limit: int = 0) -> dict:
    stats = {"extracted": 0, "inactive": 0, "missing_snapshot": 0, "errors": 0}
    with session_scope(config) as session:
        run = start_run(session, "extract")
        candidates = list(session.exec(select(Candidate)).all())
        processed = 0
        for candidate in candidates:
            if limit > 0 and processed >= limit:
                break
            if candidate.status == "inactive":
                _mark_inactive(session, candidate.slug_key)
                stats["inactive"] += 1
                continue
            if candidate.status != "active":
                continue
            snapshot = session.exec(
                select(RawSnapshot).where(RawSnapshot.slug_key == candidate.slug_key)
            ).first()
            if snapshot is None or not snapshot.json_path:
                stats["missing_snapshot"] += 1
                continue
            try:
                bundle = json.loads(Path(snapshot.json_path).read_text(encoding="utf-8"))
                profile = parse_bundle(bundle)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Could not extract %s: %s", candidate.slug, exc)
                stats["errors"] += 1
                continue
            _upsert_business(session, candidate.slug_key, profile)
            stats["extracted"] += 1
            processed += 1
        finish_run(session, run, stats)
    logger.info("Extract finished: %s businesses", stats["extracted"])
    return stats


def _mark_inactive(session, slug_key: str) -> None:
    row = session.exec(select(Business).where(Business.slug_key == slug_key)).first()
    if row is None:
        return
    row.booking_active = False
    row.updated_at = utcnow()
    session.add(row)
    session.commit()


def _upsert_business(session, slug_key: str, profile) -> Business:
    row = session.exec(select(Business).where(Business.slug_key == slug_key)).first()
    now = utcnow()
    if row is None:
        row = Business(
            slug_key=slug_key,
            slug=profile.slug,
            outreach_status="new",
            do_not_contact=False,
        )
    for name in TEXT_FIELDS:
        setattr(row, name, getattr(profile, name) or "")
    row.slug_key = slug_key
    row.business_types_json = dumps(profile.business_types)
    row.phones_json = dumps(profile.phones)
    row.services_json = dumps(profile.services)
    row.service_count = profile.service_count
    row.staff_count = profile.staff_count
    row.accepts_new_clients = profile.accepts_new_clients
    row.booking_active = True
    row.updated_at = now
    session.add(row)
    session.commit()
    session.refresh(row)
    _replace_source_contacts(session, row.id, "booking_page", _booking_contacts(row.id, profile))
    session.commit()
    return row


def _booking_contacts(business_id: int, profile) -> list[Contact]:
    rows: list[Contact] = []
    if profile.email:
        rows.append(
            Contact(
                business_id=business_id,
                kind="email",
                value=profile.email,
                source="booking_page",
                is_generic=is_generic_email(profile.email),
                confidence="displayed",
            )
        )
    for phone in profile.phones:
        rows.append(
            Contact(
                business_id=business_id,
                kind="phone",
                value=phone,
                source="booking_page",
                confidence="displayed",
            )
        )
    for kind in ("website", "instagram", "facebook", "tiktok", "yelp", "google_url"):
        value = getattr(profile, kind)
        if value:
            rows.append(
                Contact(
                    business_id=business_id,
                    kind="google" if kind == "google_url" else kind,
                    value=value,
                    source="booking_page",
                    confidence="displayed",
                )
            )
    return rows


def _replace_source_contacts(session, business_id: int, source: str, rows: list[Contact]) -> None:
    existing = session.exec(
        select(Contact).where(Contact.business_id == business_id, Contact.source == source)
    ).all()
    for old in existing:
        session.delete(old)
    session.flush()
    for row in rows:
        session.add(row)
