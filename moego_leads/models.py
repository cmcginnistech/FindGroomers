"""SQLite tables for candidates, public business profiles, and run history."""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Field, SQLModel


class Candidate(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    slug_key: str = Field(index=True, unique=True)
    slug: str
    booking_url: str
    sources_json: str = "[]"
    first_seen: datetime
    last_seen: datetime
    status: str = "pending"  # pending | active | inactive | error
    last_checked_at: datetime | None = None
    last_error: str | None = None


class Business(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    slug_key: str = Field(index=True, unique=True)
    slug: str
    business_name: str = ""
    booking_url: str = ""
    business_type: str = ""
    business_types_json: str = "[]"
    phone: str = ""
    phones_json: str = "[]"
    email: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    service_area: str = ""
    website: str = ""
    instagram: str = ""
    facebook: str = ""
    tiktok: str = ""
    yelp: str = ""
    google_url: str = ""
    services_json: str = "[]"
    service_count: int = 0
    staff_count: int = 0
    hours: str = ""
    accepts_new_clients: bool | None = None
    deposit_policy: str = ""
    description: str = ""
    og_image: str = ""
    custom_domain: str = ""
    uses_moego_embed: bool = False
    booking_active: bool = False
    lead_score: int = 0
    score_breakdown_json: str = "{}"
    pitch_notes: str = ""
    outreach_status: str = "new"
    outreach_notes: str = ""
    do_not_contact: bool = False
    match_confidence: str = ""
    last_checked_at: datetime | None = None
    enriched_at: datetime | None = None
    updated_at: datetime | None = None


class Contact(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    business_id: int = Field(index=True)
    kind: str
    value: str
    source: str
    confidence: str = ""
    is_generic: bool = False


class RawSnapshot(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    slug_key: str = Field(index=True, unique=True)
    fetched_at: datetime
    json_path: str = ""
    http_status: int = 0
    title: str = ""


class Run(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    command: str
    started_at: datetime
    finished_at: datetime | None = None
    stats_json: str = "{}"
