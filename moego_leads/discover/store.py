"""Persist and merge discovery hits into the candidates table."""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Session, select

from moego_leads.db import dumps, loads
from moego_leads.discover.normalize import DiscoveryHit, prefer_slug, prefer_url
from moego_leads.models import Candidate


def save_hits(session: Session, hits: list[DiscoveryHit], now: datetime) -> dict[str, int]:
    inserted = 0
    updated = 0
    for hit in hits:
        if not hit.slug:
            continue
        row = session.exec(select(Candidate).where(Candidate.slug_key == hit.key)).first()
        if row is None:
            session.add(
                Candidate(
                    slug_key=hit.key,
                    slug=hit.slug,
                    booking_url=hit.booking_url,
                    sources_json=dumps(list(hit.sources)),
                    first_seen=now,
                    last_seen=now,
                    status="pending",
                )
            )
            inserted += 1
            continue
        sources = [str(item) for item in loads(row.sources_json, [])]
        changed = False
        for source in hit.sources:
            if source and source not in sources:
                sources.append(source)
                changed = True
        better_slug = prefer_slug(row.slug, hit.slug)
        better_url = prefer_url(row.booking_url, hit.booking_url, better_slug)
        if better_slug != row.slug or better_url != row.booking_url:
            row.slug = better_slug
            row.booking_url = better_url
            changed = True
        row.sources_json = dumps(sources)
        row.last_seen = now
        session.add(row)
        if changed:
            updated += 1
    session.commit()
    return {"inserted": inserted, "updated": updated}
