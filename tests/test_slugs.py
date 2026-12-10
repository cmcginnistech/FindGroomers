from pathlib import Path

from moego_leads.discover.normalize import (
    DiscoveryHit,
    booking_url_for_slug,
    dedupe_hits,
    hits_from_text,
    prefer_slug,
)
from moego_leads.discover.sources import build_search_queries, hits_from_cdx_records, hits_from_html, parse_cdx_body
from moego_leads.discover.store import save_hits
from moego_leads.db import utcnow
from moego_leads.models import Candidate
from sqlmodel import Session, SQLModel, create_engine, select

FIXTURES = Path(__file__).parent / "fixtures"


def test_bare_slug_and_booking_urls():
    bare = hits_from_text("SitPrettyMobileGrooming", "seeds", allow_bare=True)
    assert bare[0].slug == "SitPrettyMobileGrooming"
    assert bare[0].booking_url == booking_url_for_slug("SitPrettyMobileGrooming")

    landing = hits_from_text(
        "https://booking.moego.pet/ol/landing?name=SitPrettyMobileGrooming",
        "commoncrawl",
    )
    assert [hit.slug for hit in landing] == ["SitPrettyMobileGrooming"]

    path_hit = hits_from_text("https://booking.moego.pet/ol/OtherShop/book", "commoncrawl")
    assert [hit.slug for hit in path_hit] == ["OtherShop"]

    tracked = hits_from_text(
        "https://booking.moego.pet/ol/landing?fbclid=abc&name=GroomedLLC",
        "commoncrawl",
    )
    assert [hit.slug for hit in tracked] == ["GroomedLLC"]

    assert hits_from_text("https://booking.moego.pet/ol/landing", "commoncrawl") == []
    assert hits_from_text("https://booking.moego.pet/ol/company", "commoncrawl") == []
    assert hits_from_text("grooming daycare salon", "reverse") == []


def test_moego_online_host_keeps_its_own_url():
    hits = hits_from_text("https://sitpretty.moego.online/landing", "search")
    assert hits[0].slug == "sitpretty"
    assert hits[0].booking_url == "https://sitpretty.moego.online/"


def test_dedupe_is_case_insensitive_and_keeps_mixed_case():
    hits = dedupe_hits(
        [
            DiscoveryHit("sitprettymobilegrooming", booking_url_for_slug("sitprettymobilegrooming"), ("commoncrawl",)),
            DiscoveryHit("SitPrettyMobileGrooming", booking_url_for_slug("SitPrettyMobileGrooming"), ("seeds",)),
        ]
    )
    assert len(hits) == 1
    assert hits[0].slug == "SitPrettyMobileGrooming"
    assert hits[0].sources == ("commoncrawl", "seeds")
    assert prefer_slug("sitpretty", "SitPretty") == "SitPretty"


def test_embed_html_extracts_only_the_booking_slug():
    html = (FIXTURES / "embed_page.html").read_text(encoding="utf-8")
    hits = hits_from_html(html, "https://sitpretty.example/")
    assert [hit.slug for hit in hits] == ["SitPrettyMobileGrooming"]


def test_cdx_records_skip_errors_images_and_unrelated_pages():
    text = (FIXTURES / "cdx_sample.jsonl").read_text(encoding="utf-8")
    records, pages = parse_cdx_body(text)
    assert pages is None
    hits = dedupe_hits(hits_from_cdx_records(records))
    assert {hit.slug for hit in hits} == {"SitPrettyMobileGrooming", "OtherShop"}
    empty, page_count = parse_cdx_body('{"message": "No Captures found"}')
    assert empty == []
    assert page_count == 0
    none, counted = parse_cdx_body('{"pages": 4, "pageSize": 5, "blocks": 4}')
    assert none == []
    assert counted == 4


def test_search_query_builder_respects_the_cap():
    queries = build_search_queries(
        ["TX"],
        {"TX": ["Austin", "Dallas"]},
        ["site:booking.moego.pet/ol"],
        ["mobile grooming", "boarding"],
        cap=3,
    )
    assert len(queries) == 3
    assert queries[0] == "site:booking.moego.pet/ol"


def test_save_hits_merges_case_variants():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    hits = dedupe_hits(
        [
            DiscoveryHit("sitprettymobilegrooming", booking_url_for_slug("sitprettymobilegrooming"), ("commoncrawl",)),
            DiscoveryHit("SitPrettyMobileGrooming", booking_url_for_slug("SitPrettyMobileGrooming"), ("seeds",)),
        ]
    )
    with Session(engine) as session:
        first = save_hits(session, hits, utcnow())
        second = save_hits(session, hits, utcnow())
        rows = list(session.exec(select(Candidate)).all())
    assert first == {"inserted": 1, "updated": 0}
    assert second["inserted"] == 0
    assert len(rows) == 1
    assert rows[0].slug == "SitPrettyMobileGrooming"
    assert "seeds" in rows[0].sources_json
    assert "commoncrawl" in rows[0].sources_json
