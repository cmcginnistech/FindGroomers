"""Review public MoeGo leads and record outreach status."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st
from sqlmodel import Session, select

from moego_leads.config import Config
from moego_leads.db import get_engine, loads, utcnow
from moego_leads.models import Business

STATUS_OPTIONS = (
    "new",
    "contacted",
    "replied",
    "not_interested",
    "do_not_contact",
)
STATUS_LABELS = {
    "new": "New",
    "contacted": "Contacted",
    "replied": "Replied",
    "not_interested": "Not interested",
    "do_not_contact": "Do not contact",
}


def main() -> None:
    st.set_page_config(page_title="MoeGo leads", layout="wide")
    st.title("MoeGo leads")
    st.caption(
        "Public business contacts only. Exports omit anyone marked do-not-contact. "
        "Outreach mail still has to meet CAN-SPAM."
    )
    config = Config.load()
    if not config.database_path.exists():
        st.info("No database yet. From this folder, run `python -m moego_leads run-all` or the individual commands.")
        return

    with Session(get_engine(config)) as session:
        businesses = list(session.exec(select(Business)).all())
    if not businesses:
        st.info("The database has no businesses yet. Run verify and extract first.")
        return

    states = sorted({row.state or "Unknown" for row in businesses})
    types = sorted({row.business_type or "Unknown" for row in businesses})
    with st.sidebar:
        st.header("Filters")
        chosen_states = st.multiselect("State", states, default=states)
        chosen_types = st.multiselect("Type", types, default=types)
        min_score = st.slider("Minimum score", 0, 100, 0)
        email_only = st.checkbox("Has email")
        hide_dnc = st.checkbox("Hide do-not-contact", value=True)

    visible = []
    for row in businesses:
        if chosen_states and (row.state or "Unknown") not in chosen_states:
            continue
        if chosen_types and (row.business_type or "Unknown") not in chosen_types:
            continue
        if (row.lead_score or 0) < min_score:
            continue
        if email_only and not row.email:
            continue
        if hide_dnc and (row.do_not_contact or row.outreach_status == "do_not_contact"):
            continue
        visible.append(row)
    visible.sort(key=lambda row: (-(row.lead_score or 0), (row.business_name or "").lower()))

    st.write(f"{len(visible)} businesses")
    if not visible:
        st.warning("Nothing matches these filters.")
        return

    labels = {
        row.id: f"{row.lead_score:3d}  {row.business_name or row.slug}  ({row.state or '??'})"
        for row in visible
    }
    selected_id = st.selectbox(
        "Business",
        options=[row.id for row in visible],
        format_func=lambda item: labels.get(item, str(item)),
    )
    selected = next(row for row in visible if row.id == selected_id)
    _detail(config, selected)


def _detail(config: Config, row: Business) -> None:
    left, right = st.columns((1, 1))
    phones = [str(item) for item in loads(row.phones_json, [])]
    other_phones = ", ".join(phone for phone in phones if phone != row.phone) or "—"
    types = ", ".join(str(item) for item in loads(row.business_types_json, [])) or row.business_type or "—"
    with left:
        st.subheader(row.business_name or row.slug)
        st.write(row.pitch_notes or "No pitch notes yet. Run `python -m moego_leads score`.")
        if row.booking_url:
            st.link_button("Open booking page", row.booking_url)
        if row.website:
            st.link_button("Open website", row.website)
        st.write(
            {
                "Phone": row.phone or "—",
                "Other phones": other_phones,
                "Email": row.email or "—",
                "City": row.city or "—",
                "State": row.state or "—",
                "ZIP": row.zip or "—",
                "Address": row.address or "—",
                "Service area": row.service_area or "—",
                "Type": types,
                "Services": row.service_count,
                "Staff shown": row.staff_count,
                "Hours": row.hours or "—",
                "Accepts new clients": _yes_no(row.accepts_new_clients),
                "Deposit / no-show": row.deposit_policy or "—",
                "Score": row.lead_score,
                "Booking active": "yes" if row.booking_active else "no",
                "MoeGo on their domain": "yes" if row.uses_moego_embed else "no",
                "Match confidence": row.match_confidence or "—",
            }
        )
    with right:
        st.markdown("**Social**")
        st.write(
            {
                "Instagram": row.instagram or "—",
                "Facebook": row.facebook or "—",
                "TikTok": row.tiktok or "—",
            }
        )
        if row.description:
            st.markdown("**Description**")
            st.write(row.description)
        services = [item for item in loads(row.services_json, []) if isinstance(item, dict)]
        if services:
            st.markdown("**Services**")
            st.dataframe(
                [
                    {
                        "Name": item.get("name"),
                        "Category": item.get("category"),
                        "Kind": item.get("kind"),
                        "Price": item.get("price"),
                    }
                    for item in services
                ],
                hide_index=True,
                width="stretch",
            )
        breakdown = loads(row.score_breakdown_json, {})
        if breakdown:
            st.markdown("**Score breakdown**")
            st.json(breakdown)

    st.divider()
    current = row.outreach_status if row.outreach_status in STATUS_OPTIONS else "new"
    # A form submits the status, note, and flag together. A plain button can
    # run before the text area has sent its latest value.
    with st.form(f"outreach-{row.id}"):
        status = st.selectbox(
            "Outreach status",
            STATUS_OPTIONS,
            index=STATUS_OPTIONS.index(current),
            format_func=lambda item: STATUS_LABELS[item],
        )
        notes = st.text_area("Notes", value=row.outreach_notes or "")
        do_not_contact = st.checkbox(
            "Do not contact",
            value=bool(row.do_not_contact or current == "do_not_contact"),
        )
        submitted = st.form_submit_button("Save status")
    if submitted:
        _save(config, row.id, status, notes, do_not_contact)
        st.success("Saved.")
        st.rerun()


def _save(config: Config, business_id: int, status: str, notes: str, do_not_contact: bool) -> None:
    flag = bool(do_not_contact or status == "do_not_contact")
    with Session(get_engine(config)) as session:
        row = session.get(Business, business_id)
        if row is None:
            return
        row.outreach_status = "do_not_contact" if flag else status
        row.outreach_notes = notes.strip()
        row.do_not_contact = flag
        row.updated_at = utcnow()
        session.add(row)
        session.commit()


def _yes_no(value: bool | None) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "unknown"


if __name__ == "__main__":
    main()
