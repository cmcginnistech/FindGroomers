import json
from pathlib import Path

from moego_leads.extract.profile import parse_bundle, parse_shell
from moego_leads.score.pitch import render_pitch
from moego_leads.score.scoring import compute_score
from moego_leads.verify.capture import bucket_for, classify_capture, redact_private_fields

FIXTURES = Path(__file__).parent / "fixtures"
WEIGHTS = {
    "email": 25,
    "phone": 15,
    "website": 10,
    "active_booking": 15,
    "per_service": 1,
    "service_cap": 15,
    "per_staff": 3,
    "staff_cap": 10,
    "mobile": 10,
    "salon_only": 4,
    "social": 5,
    "boarding_or_daycare": 6,
}
PRODUCT = {
    "name": "YourApp",
    "pitch_template": "{summary} — pitch {product_name}: {feature}.",
    "features": {
        "no_website": "a booking page on their own domain, with deposits and reminders",
        "mobile": "route-aware scheduling",
        "default": "online booking",
    },
}


def test_shell_meta_from_fixture():
    html = (FIXTURES / "landing_shell.html").read_text(encoding="utf-8")
    shell = parse_shell(html)
    assert shell["title"] == "Online booking - Sit Pretty Express Grooming"
    assert shell["og_image"] == "https://cdn.example.com/sitpretty.png"
    assert "Bradenton" in shell["meta_description"]


def test_profile_uses_observed_moego_fields_and_skips_owner_email():
    bundle = json.loads((FIXTURES / "sitpretty_bundle.json").read_text(encoding="utf-8"))
    profile = parse_bundle(bundle)
    assert profile.business_name == "Sit Pretty Express Grooming"
    assert profile.phone == "(616) 523-3398"
    assert "(941) 840-2936" in profile.phones
    assert profile.email == ""
    assert profile.city == "Bradenton"
    assert profile.state == "FL"
    assert profile.zip == "34209"
    assert profile.address.startswith("4850 50th ST W")
    assert profile.facebook == "https://facebook.com/sitprettyllc"
    assert profile.business_type == "grooming"
    assert "mobile" not in profile.business_types
    assert profile.accepts_new_clients is False
    assert profile.deposit_policy == ""
    assert profile.staff_count == 1
    assert profile.service_count == 3
    names = [item["name"] for item in profile.services]
    assert "Hidden service" not in names
    nail = next(item for item in profile.services if item["name"].startswith("Nail Trim"))
    shave = next(item for item in profile.services if item["name"] == "Cat Shave Down")
    assert nail["price"] == "$15"
    assert shave["price"] == "Starting at $125"
    assert "Mon 10:00 AM-5:00 PM" in profile.hours
    assert "Wed 9:30 AM-5:00 PM" in profile.hours
    assert "Sat closed" in profile.hours
    assert "Within 15 miles" in profile.service_area
    assert "34210" in profile.service_area
    assert profile.og_image == "https://cdn.example.com/sitpretty.png"
    assert classify_capture(bundle) == "active"


def test_disabled_booking_page_is_inactive():
    bundle = {
        "title": "Online booking",
        "body_text": "",
        "responses": {"business_info": {"businessInfo": {"isEnable": 0, "isAvailable": False, "setting": {}}}},
    }
    assert classify_capture(bundle) == "inactive"
    assert classify_capture({"title": "Business not found", "body_text": "business not found", "responses": {}}) == "inactive"


def test_account_fields_are_removed_from_saved_json():
    cleaned = redact_private_fields(
        {
            "businessName": "Shop",
            "ownerEmail": "owner@secret.example",
            "invitationCode": "abc",
            "twilioInfo": {"twilioNumber": "+15555550123"},
        }
    )
    assert cleaned == {"businessName": "Shop"}


def test_sensitive_responses_are_not_kept():
    assert bucket_for("https://booking.moego.pet/api/grooming/ob/v2/client/business/info?name=Shop") == "business_info"
    assert bucket_for("https://booking.moego.pet/moego.api.online_booking.v1.OBClientService/GetOBClientInfo") is None
    assert bucket_for("https://booking.moego.pet/api/customer/ob/v2/client/pet/setting") is None
    assert bucket_for("https://maps.googleapis.com/maps/api/js") is None


def test_score_caps_and_pitch_mentions_the_gap():
    full, _ = compute_score(
        has_email=True,
        has_phone=True,
        has_website=True,
        active=True,
        service_count=40,
        staff_count=10,
        types={"grooming", "mobile", "daycare"},
        has_social=True,
        weights=WEIGHTS,
    )
    assert full == 100
    salon_phone, parts = compute_score(
        has_email=False,
        has_phone=True,
        has_website=False,
        active=False,
        service_count=0,
        staff_count=0,
        types={"grooming"},
        has_social=False,
        weights=WEIGHTS,
    )
    assert salon_phone == 19
    assert parts == {"phone": 15, "salon": 4}
    note = render_pitch(
        business_type="grooming",
        business_types=["grooming"],
        city="Bradenton",
        state="FL",
        service_count=3,
        website="",
        email="",
        product=PRODUCT,
    )
    assert note.startswith("Groomer in Bradenton, FL, 3 services, books via MoeGo, no website")
    assert "YourApp" in note
    assert "own domain" in note
