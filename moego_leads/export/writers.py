"""CRM-friendly CSV and Excel exports. Do-not-contact rows are omitted."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from openpyxl import Workbook
from sqlmodel import select

from moego_leads.config import Config
from moego_leads.db import finish_run, loads, session_scope, start_run
from moego_leads.models import Business

COLUMNS = (
    "Company Name",
    "Phone Number",
    "Other Phones",
    "Email",
    "Website URL",
    "Street Address",
    "City",
    "State/Region",
    "Postal Code",
    "Industry",
    "Lead Source",
    "MoeGo Slug",
    "MoeGo Booking URL",
    "Business Type",
    "Service Area",
    "Service Count",
    "Staff Count",
    "Hours",
    "Accepts New Clients",
    "Service Summary",
    "Instagram",
    "Facebook",
    "TikTok",
    "Lead Score",
    "Pitch Notes",
    "Outreach Status",
    "Do Not Contact",
    "Uses MoeGo On Own Domain",
    "Last Checked",
)


def include_in_export(business: Business) -> bool:
    if business.do_not_contact:
        return False
    return (business.outreach_status or "") != "do_not_contact"


def export_leads(config: Config, formats: list[str]) -> dict:
    selected = [item.strip().lower() for item in formats if item.strip()]
    with session_scope(config) as session:
        run = start_run(session, "export")
        businesses = list(session.exec(select(Business)).all())
        rows = [_row(business) for business in businesses if include_in_export(business)]
        rows.sort(key=lambda item: (-int(item["Lead Score"] or 0), item["Company Name"].lower()))
        directory = config.export_dir
        directory.mkdir(parents=True, exist_ok=True)
        stem = (config.section("export").get("filename_stem") or "leads")
        written: dict[str, str] = {}
        if "csv" in selected:
            path = directory / f"{stem}.csv"
            _write_csv(path, rows)
            written["csv"] = str(path)
        if "xlsx" in selected:
            path = directory / f"{stem}.xlsx"
            _write_xlsx(path, rows)
            written["xlsx"] = str(path)
        stats = {"rows": len(rows), "omitted_do_not_contact": len(businesses) - len(rows), **written}
        finish_run(session, run, stats)
    return stats


def _row(business: Business) -> dict[str, object]:
    types = [str(item) for item in loads(business.business_types_json, [])]
    phones = [str(item) for item in loads(business.phones_json, [])]
    others = [phone for phone in phones if phone != business.phone]
    accepts = business.accepts_new_clients
    if accepts is True:
        accepts_text = "yes"
    elif accepts is False:
        accepts_text = "no"
    else:
        accepts_text = ""
    checked = business.last_checked_at or business.updated_at
    return {
        "Company Name": business.business_name,
        "Phone Number": business.phone,
        "Other Phones": "; ".join(others),
        "Email": business.email,
        "Website URL": business.website,
        "Street Address": business.address,
        "City": business.city,
        "State/Region": business.state,
        "Postal Code": business.zip,
        "Industry": _industry(business.business_type, types),
        "Lead Source": "MoeGo public booking page",
        "MoeGo Slug": business.slug,
        "MoeGo Booking URL": business.booking_url,
        "Business Type": business.business_type,
        "Service Area": business.service_area,
        "Service Count": business.service_count,
        "Staff Count": business.staff_count,
        "Hours": business.hours,
        "Accepts New Clients": accepts_text,
        "Service Summary": _service_summary(business.services_json),
        "Instagram": business.instagram,
        "Facebook": business.facebook,
        "TikTok": business.tiktok,
        "Lead Score": business.lead_score,
        "Pitch Notes": business.pitch_notes,
        "Outreach Status": business.outreach_status,
        "Do Not Contact": "no",
        "Uses MoeGo On Own Domain": "yes" if business.uses_moego_embed else "no",
        "Last Checked": checked.isoformat(timespec="seconds") if checked else "",
    }


def _industry(business_type: str, types: list[str]) -> str:
    if "mobile" in types:
        return "Mobile pet grooming"
    return {
        "grooming": "Pet grooming",
        "boarding": "Pet boarding",
        "daycare": "Pet daycare",
        "training": "Pet training",
        "walking": "Dog walking",
    }.get(business_type, "Pet care")


def _service_summary(services_json: str, limit: int = 12) -> str:
    try:
        items = json.loads(services_json or "[]")
    except json.JSONDecodeError:
        return ""
    parts: list[str] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or ""
        price = item.get("price") or ""
        parts.append(f"{name} ({price})" if price else str(name))
    extra = len(items) - limit
    if extra > 0:
        parts.append(f"+{extra} more")
    return "; ".join(parts)


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COLUMNS))
        writer.writeheader()
        writer.writerows(rows)


def _write_xlsx(path: Path, rows: list[dict]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Leads"
    sheet.append(list(COLUMNS))
    for row in rows:
        sheet.append([row.get(column, "") for column in COLUMNS])
    sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = "A2"
    workbook.save(path)
