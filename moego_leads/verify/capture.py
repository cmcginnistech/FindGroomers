"""Decide which booking-page responses are public business data."""

from __future__ import annotations

from urllib.parse import urlparse

# Paths the public booking page loads for the business itself.
# Observed on booking.moego.pet for SitPrettyMobileGrooming.
BUCKETS = (
    ("/client/business/info", "business_info"),
    ("/client/business/preference", "preference"),
    ("/client/business/profile", "profile"),
    ("/client/business/config", "config"),
    ("/client/business/location", "location"),
    ("/bookOnline/zipcode", "zipcodes"),
    ("GetApplicableOfferings", "offerings"),
    ("ListBookingCareTypes", "care_types"),
    ("GetAcceptedCustomerTypes", "accepted_customer_types"),
    ("GetAvailableServiceItemTypes", "service_item_types"),
    ("ListPackages", "packages"),
)

# Pet intake, customer records, payments, and telemetry are never stored.
SENSITIVE_URL_PARTS = (
    "getobclientinfo",
    "creditcard",
    "recordtraffic",
    "/pet/",
    "pet/setting",
    "/customer/",
    "appointment",
    "/question",
    "sentry.io",
    "posthog",
    "growthbook",
    "googleapis.com",
    "rum-dd",
)

NOT_FOUND_PHRASES = (
    "business not found",
    "page not found",
    "booking is currently unavailable",
    "booking unavailable",
    "this page isn't available",
    "this page is not available",
    "shop not found",
    "store not found",
)


def host_is_moego(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return host.endswith("moego.pet") or host.endswith("moego.online")


def is_sensitive_url(url: str) -> bool:
    lower = url.lower()
    return any(part in lower for part in SENSITIVE_URL_PARTS)


def bucket_for(url: str) -> str | None:
    if not host_is_moego(url) or is_sensitive_url(url):
        return None
    for needle, name in BUCKETS:
        if needle in url:
            return name
    return None


# Account and telephony fields that are not shown as the public contact card.
REDACT_KEYS = {
    "owneremail",
    "invitationcode",
    "twilioinfo",
    "twilionumber",
    "accesstoken",
    "refreshtoken",
    "password",
    "secret",
}


def redact_private_fields(value: object) -> object:
    """Drop account fields before a debug snapshot is written to disk."""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in REDACT_KEYS:
                continue
            cleaned[key] = redact_private_fields(item)
        return cleaned
    if isinstance(value, list):
        return [redact_private_fields(item) for item in value]
    return value


def payload_is_sensitive(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    keys = {str(key).lower() for key in payload}
    return bool(keys & {"creditcardlist", "cardnumber", "cvv", "ssn"})


def classify_capture(bundle: dict) -> str:
    """Return active, inactive, or error for one captured booking page."""
    if bundle.get("blocked"):
        return "error"
    responses = bundle.get("responses") or {}
    info = responses.get("business_info")
    if isinstance(info, dict) and _info_disabled(info):
        return "inactive"
    if _locations_disabled(responses.get("location")):
        return "inactive"
    text = f"{bundle.get('title') or ''}\n{bundle.get('body_text') or ''}".lower()
    if any(phrase in text for phrase in NOT_FOUND_PHRASES):
        return "inactive"
    if _has_business_name(bundle):
        return "active"
    status = int(bundle.get("http_status") or 0)
    if status == 404:
        return "inactive"
    return "error"


def _info_disabled(info: dict) -> bool:
    node = info.get("businessInfo") if isinstance(info.get("businessInfo"), dict) else info
    if not isinstance(node, dict):
        return False
    if node.get("isEnable") in (0, False, "0"):
        return True
    if node.get("isAvailable") is False:
        return True
    setting = node.get("setting") if isinstance(node.get("setting"), dict) else {}
    if setting.get("isEnable") in (0, False, "0"):
        return True
    message = str(info.get("message") or node.get("message") or "").lower()
    return any(phrase in message for phrase in NOT_FOUND_PHRASES)


def _locations_disabled(locations: object) -> bool:
    if not isinstance(locations, list) or not locations:
        return False
    flags = []
    for item in locations:
        if isinstance(item, dict) and "isEnable" in item:
            flags.append(item.get("isEnable") in (0, False, "0"))
    return bool(flags) and all(flags)


def _has_business_name(bundle: dict) -> bool:
    responses = bundle.get("responses") or {}
    preference = responses.get("preference") if isinstance(responses.get("preference"), dict) else {}
    profile_wrap = responses.get("profile") if isinstance(responses.get("profile"), dict) else {}
    profile = profile_wrap.get("profile") if isinstance(profile_wrap.get("profile"), dict) else profile_wrap
    if (preference.get("businessName") or profile.get("businessName") or "").strip():
        return True
    title = (bundle.get("title") or "").strip()
    if title.lower().startswith("online booking -") and title.split("-", 1)[-1].strip():
        return True
    return False
