"""Score active businesses and write pitch notes."""

from __future__ import annotations

import logging

from sqlmodel import select

from moego_leads.config import Config
from moego_leads.db import dumps, finish_run, loads, session_scope, start_run, utcnow
from moego_leads.models import Business
from moego_leads.score.pitch import render_pitch
from moego_leads.score.scoring import compute_score

logger = logging.getLogger(__name__)


def score(config: Config) -> dict:
    product = config.product()
    if (product.get("name") or "").strip() in {"", "YourApp"}:
        logger.warning("Set product.name and product.features in config.yaml before you send pitches.")
    weights = config.score_weights()
    stats = {"scored": 0}
    with session_scope(config) as session:
        run = start_run(session, "score")
        rows = list(session.exec(select(Business)).all())
        for row in rows:
            types = [str(item) for item in loads(row.business_types_json, [])]
            total, parts = compute_score(
                has_email=bool(row.email),
                has_phone=bool(row.phone),
                has_website=bool(row.website),
                active=bool(row.booking_active),
                service_count=row.service_count or 0,
                staff_count=row.staff_count or 0,
                types=types,
                has_social=bool(row.instagram or row.facebook or row.tiktok),
                weights=weights,
            )
            row.lead_score = total
            row.score_breakdown_json = dumps(parts)
            row.pitch_notes = render_pitch(
                business_type=row.business_type,
                business_types=types,
                city=row.city,
                state=row.state,
                service_count=row.service_count or 0,
                website=row.website,
                email=row.email,
                product=product,
            )
            row.updated_at = utcnow()
            session.add(row)
            stats["scored"] += 1
        session.commit()
        finish_run(session, run, stats)
    logger.info("Scored %s businesses", stats["scored"])
    return stats
