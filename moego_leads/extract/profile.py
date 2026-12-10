"""Build a public business profile from a captured MoeGo booking bundle.

Field names below are the ones the public booking page loaded for
SitPrettyMobileGrooming. ownerEmail is intentionally ignored: it is an
account field, not the address shown to a visitor. Pet intake questions,
customer records, and card data are not part of the bundle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from moego_leads.extract.contacts import (
    extract_emails,
    extract_phones,
    is_generic_email,
    normalize_phone,
    prefer_generic_email,
)

ITEM_TYPES = {
    1: "grooming",
    2: "boarding",
    3: "daycare",
    4: "evaluation",
    5: "walking",
    6: "training",
}
TYPE_ORDER = ("mobile", "grooming", "boarding", "daycare", "training", "walking", "evaluation")
KEYWORD_TYPES = (
    ("mobile", re.compile(r"\b(mobile|house[\s-]?call|we come to you)\b", re.I)),
    ("boarding", re.compile(r"\b(boarding|overnight stay)\b", re.I)),
    ("daycare", re.compile(r"\b(daycare|day care)\b", re.I)),
    ("training", re.compile(r"\b(training|obedience)\b", re.I)),
    ("grooming", re.compile(r"\b(groom|salon|bath|nail trim)\b", re.I)),
)
MOBILE_STOPPED = re.compile(
    r"can.?t offer mobile|cannot offer mobile|not offer(?:ing)? mobile|no longer (?:offer )?mobile",
    re.I,
)
NOT_ACCEPTING_NEW = re.compile(
    r"not accepting new|not taking new|no longer accepting new|client list is full|"
    r"not currently accepting new",
    re.I,
)
ACCEPTING_NEW = re.compile(r"accepting new clients|new clients welcome|now accepting new", re.I)
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
STATE_NAMES = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}
SOCIAL_HOSTS = {
    "facebook.com": "facebook",
    "instagram.com": "instagram",
    "tiktok.com": "tiktok",
    "yelp.com": "yelp",
}


@dataclass
class PublicProfile:
    business_name: str = ""
    slug: str = ""
    booking_url: str = ""
    business_type: str = ""
    business_types: list[str] = field(default_factory=list)
    phone: str = ""
    phones: list[str] = field(default_factory=list)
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
    services: list[dict] = field(default_factory=list)
    service_count: int = 0
    staff_count: int = 0
    hours: str = ""
    accepts_new_clients: bool | None = None
    deposit_policy: str = ""
    description: str = ""
    og_image: str = ""

    def as_dict(self) -> dict:
        return {
            "business_name": self.business_name,
            "slug": self.slug,
            "booking_url": self.booking_url,
            "business_type": self.business_type,
            "business_types": self.business_types,
            "phone": self.phone,
            "phones": self.phones,
            "email": self.email,
            "address": self.address,
            "city": self.city,
            "state": self.state,
            "zip": self.zip,
            "service_area": self.service_area,
            "website": self.website,
            "instagram": self.instagram,
            "facebook": self.facebook,
            "tiktok": self.tiktok,
            "yelp": self.yelp,
            "google_url": self.google_url,
            "services": self.services,
            "service_count": self.service_count,
            "staff_count": self.staff_count,
            "hours": self.hours,
            "accepts_new_clients": self.accepts_new_clients,
            "deposit_policy": self.deposit_policy,
            "description": self.description,
            "og_image": self.og_image,
        }


def parse_shell(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html or "", "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    og = _meta(soup, "og:image", "property")
    description = _meta(soup, "description", "property") or _meta(soup, "description", "name")
    return {"title": title, "og_image": og, "meta_description": description}


def parse_bundle(bundle: dict) -> PublicProfile:
    responses = bundle.get("responses") or {}
    info = _dict(responses.get("business_info"))
    business_info = _dict(info.get("businessInfo")) or info
    setting = _dict(business_info.get("setting"))
    preference = _dict(responses.get("preference"))
    profile_wrap = _dict(responses.get("profile"))
    profile = _dict(profile_wrap.get("profile")) or profile_wrap
    config = _dict(responses.get("config"))
    components = _components(config)
    currency = str(preference.get("currencySymbol") or "$")

    services, staff_ids = _services(responses.get("offerings"), responses.get("packages"), currency)
    texts = _public_texts(bundle, profile, setting, components)
    blob = "\n".join(texts)
    phones = _phones(profile, preference, components, blob, bundle.get("links") or [])
    emails = _emails(profile, blob, bundle.get("links") or [])
    social = _social(profile, preference, bundle.get("links") or [])
    website = _website(profile, preference, bundle.get("links") or [])
    city = str(preference.get("addressCity") or "").strip()
    state = normalize_state(str(preference.get("addressState") or ""))
    zip_code = str(preference.get("addressZipcode") or "").strip()
    zip_rows = responses.get("zipcodes") if isinstance(responses.get("zipcodes"), list) else []
    if not city and zip_rows:
        first = zip_rows[0] if isinstance(zip_rows[0], dict) else {}
        city = str(first.get("placeName") or "")
        state = state or normalize_state(str(first.get("stateAbbreviation") or first.get("state") or ""))
    types = _types(
        services,
        _dict(responses.get("care_types")),
        _dict(responses.get("service_item_types")),
        "\n".join([str(preference.get("businessName") or ""), str(profile.get("businessName") or ""), blob]),
    )
    description = _description(profile, components, bundle, setting)
    name = (
        str(profile.get("businessName") or "").strip()
        or str(preference.get("businessName") or "").strip()
        or _name_from_title(str(bundle.get("title") or ""))
    )
    address = str(preference.get("address") or "").strip()
    if not address:
        street = str(preference.get("address1") or "").strip()
        address = ", ".join(part for part in (street, city, state, zip_code) if part)

    profile_out = PublicProfile(
        business_name=name,
        slug=str(bundle.get("slug") or setting.get("bookOnlineName") or preference.get("bookOnlineName") or ""),
        booking_url=str(bundle.get("booking_url") or ""),
        business_type=_primary_type(types, services),
        business_types=sorted(types, key=lambda item: TYPE_ORDER.index(item) if item in TYPE_ORDER else 99),
        phone=phones[0] if phones else "",
        phones=phones,
        email=prefer_generic_email(emails),
        address=address,
        city=city,
        state=state,
        zip=zip_code,
        service_area=_service_area(setting, zip_rows),
        website=website,
        instagram=social.get("instagram", ""),
        facebook=social.get("facebook", ""),
        tiktok=social.get("tiktok", ""),
        yelp=social.get("yelp", ""),
        google_url=social.get("google", ""),
        services=services,
        service_count=len(services),
        staff_count=len(staff_ids),
        hours=_hours(components),
        accepts_new_clients=_accepts_new(blob, setting, responses.get("accepted_customer_types")),
        deposit_policy=_deposit(setting, blob),
        description=description[:4000],
        og_image=str(bundle.get("og_image") or profile.get("avatarPath") or preference.get("avatarPath") or ""),
    )
    return profile_out


def normalize_state(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) == 2 and cleaned.isalpha():
        return cleaned.upper()
    return STATE_NAMES.get(cleaned.lower(), cleaned)


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _meta(soup: BeautifulSoup, key: str, attr: str) -> str:
    tag = soup.find("meta", attrs={attr: key})
    if tag is None:
        return ""
    return str(tag.get("content") or "").strip()


def _components(config: dict) -> list[dict]:
    rows = []
    for item in config.get("pageComponents") or []:
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _public_texts(bundle: dict, profile: dict, setting: dict, components: list[dict]) -> list[str]:
    texts = [
        str(profile.get("description") or ""),
        str(setting.get("description") or ""),
        str(bundle.get("meta_description") or ""),
        str(bundle.get("body_text") or ""),
    ]
    for component in components:
        if component.get("text"):
            texts.append(str(component["text"]))
    return [text for text in texts if text.strip()]


def _description(profile: dict, components: list[dict], bundle: dict, setting: dict) -> str:
    about = ""
    for component in components:
        if component.get("component") == "aboutUs" and component.get("text"):
            about = str(component["text"]).strip()
            break
    return (
        str(profile.get("description") or "").strip()
        or about
        or str(bundle.get("meta_description") or "").strip()
        or str(setting.get("description") or "").strip()
    )


def _name_from_title(title: str) -> str:
    if " - " not in title:
        return ""
    return title.split(" - ", 1)[1].strip()


def _phones(profile: dict, preference: dict, components: list[dict], blob: str, links: list) -> list[str]:
    raw: list[str] = []
    for component in components:
        if component.get("component") == "contact" and component.get("phone"):
            raw.append(str(component["phone"]))
        elif component.get("phone"):
            raw.append(str(component["phone"]))
    for value in (profile.get("phoneNumber"), preference.get("phoneNumber")):
        if value:
            raw.append(str(value))
    for link in links:
        if isinstance(link, str) and link.lower().startswith("tel:"):
            raw.append(link)
    phones: list[str] = []
    for value in raw:
        phone = normalize_phone(value)
        if phone and phone not in phones:
            phones.append(phone)
    for phone in extract_phones(blob):
        if phone not in phones:
            phones.append(phone)
    return phones


def _emails(profile: dict, blob: str, links: list) -> list[str]:
    # businessEmail is the published profile field. ownerEmail is not read.
    raw = str(profile.get("businessEmail") or "")
    found = extract_emails(raw)
    for email in extract_emails(blob):
        if email not in found:
            found.append(email)
    for link in links:
        if isinstance(link, str) and link.lower().startswith("mailto:"):
            for email in extract_emails(link):
                if email not in found:
                    found.append(email)
    return found


def _website(profile: dict, preference: dict, links: list) -> str:
    for value in (profile.get("website"), preference.get("website")):
        website = clean_website(str(value or ""))
        if website:
            return website
    for link in links:
        if not isinstance(link, str):
            continue
        website = clean_website(link)
        if website and not _social_kind(link) and "google." not in urlparse(link).netloc.lower():
            return website
    return ""


def clean_website(value: str) -> str:
    raw = (value or "").strip()
    if not raw or raw.lower().startswith(("mailto:", "tel:", "javascript:")):
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    if not raw.startswith("http"):
        raw = "https://" + raw
    parsed = urlparse(raw)
    host = parsed.netloc.lower()
    if not host or "moego.pet" in host or host.endswith("moego.online"):
        return ""
    return raw.split("#")[0]


def _social(profile: dict, preference: dict, links: list) -> dict[str, str]:
    found = {
        "facebook": clean_social("facebook", str(profile.get("facebook") or preference.get("facebook") or "")),
        "instagram": clean_social("instagram", str(profile.get("instagram") or preference.get("instagram") or "")),
        "tiktok": clean_social("tiktok", str(profile.get("tiktok") or preference.get("tiktok") or "")),
        "yelp": clean_social("yelp", str(profile.get("yelp") or preference.get("yelp") or "")),
        "google": clean_website(str(profile.get("google") or preference.get("google") or "")),
    }
    for link in links:
        if not isinstance(link, str):
            continue
        kind = _social_kind(link)
        if kind and not found.get(kind) and "sharer" not in link.lower() and "/share" not in link.lower():
            found[kind] = clean_social(kind, link) if kind != "google" else link
    return {key: value for key, value in found.items() if value}


def clean_social(kind: str, value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    domains = {
        "facebook": "facebook.com",
        "instagram": "instagram.com",
        "tiktok": "tiktok.com",
        "yelp": "yelp.com",
    }
    domain = domains.get(kind)
    if domain is None:
        return ""
    if raw.lower().startswith("http"):
        host = urlparse(raw).netloc.lower()
        if domain not in host and not host.endswith("." + domain):
            return ""
        return raw.split("#")[0]
    raw = re.sub(rf"^(?:https?://)?(?:www\.)?{re.escape(domain)}/?", "", raw, flags=re.I).strip("/")
    if not raw or " " in raw or "/" in raw and kind != "yelp":
        # Allow a single path. Reject sentences that were not actually a handle.
        if " " in raw:
            return ""
    if not raw or any(char.isspace() for char in raw):
        return ""
    return f"https://{domain}/{raw}"


def _social_kind(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    for domain, kind in SOCIAL_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return kind
    if "google." in host and "/maps" in url:
        return "google"
    return ""


def _services(offerings: object, packages: object, currency: str) -> tuple[list[dict], set[str]]:
    services: list[dict] = []
    staff: set[str] = set()
    offering_dict = _dict(offerings)
    groups = (
        ("service", offering_dict.get("serviceCategories")),
        ("addon", offering_dict.get("addonCategories")),
    )
    for kind, categories in groups:
        if not isinstance(categories, list):
            continue
        for category in categories:
            if not isinstance(category, dict):
                continue
            category_name = str(category.get("name") or "")
            for service in category.get("services") or []:
                if not isinstance(service, dict):
                    continue
                basic = _dict(service.get("serviceBasicInfo")) or service
                if basic.get("inactive") in (True, 1, "1"):
                    continue
                name = str(basic.get("name") or "").strip()
                if not name:
                    continue
                available = _dict(basic.get("availableStaffs"))
                for staff_id in available.get("ids") or []:
                    if staff_id:
                        staff.add(str(staff_id))
                price = _price(basic.get("price"), service.get("showPrice"), currency)
                description = str(basic.get("description") or "").strip()
                services.append(
                    {
                        "name": name,
                        "category": category_name,
                        "kind": kind,
                        "price": price,
                        "duration_minutes": basic.get("duration"),
                        "description": description[:280],
                    }
                )
    package_rows = _dict(packages).get("packages") if isinstance(packages, dict) else None
    if isinstance(package_rows, list):
        for package in package_rows:
            if isinstance(package, dict) and package.get("name"):
                services.append(
                    {
                        "name": str(package["name"]),
                        "category": "Package",
                        "kind": "package",
                        "price": _price(package.get("price"), package.get("showPrice", 1), currency),
                        "duration_minutes": None,
                        "description": str(package.get("description") or "")[:280],
                    }
                )
    return services, staff


def _price(amount: object, show_price: object, currency: str) -> str:
    if show_price in (0, "0", False, None):
        return ""
    try:
        number = float(amount)
    except (TypeError, ValueError):
        return ""
    rendered = f"{currency}{int(number)}" if number.is_integer() else f"{currency}{number:.2f}"
    if show_price in (2, "2"):
        return f"Starting at {rendered}"
    return rendered


def _hours(components: list[dict]) -> str:
    working = None
    for component in components:
        if component.get("component") == "businessHours" and isinstance(component.get("workingHours"), dict):
            working = component["workingHours"]
            break
    if not working:
        return ""
    chunks: list[str] = []
    for day, label in zip(DAYS, DAY_LABELS, strict=True):
        spans = working.get(day) or []
        if not isinstance(spans, list) or not spans:
            chunks.append(f"{label} closed")
            continue
        rendered = []
        for span in spans:
            if not isinstance(span, dict):
                continue
            start = span.get("startTime")
            end = span.get("endTime")
            if start is None or end is None:
                continue
            rendered.append(f"{_minutes(start)}-{_minutes(end)}")
        chunks.append(f"{label} {', '.join(rendered)}" if rendered else f"{label} closed")
    return "; ".join(chunks)


def _minutes(value: object) -> str:
    minutes = int(value)  # type: ignore[arg-type]
    hours, mins = divmod(minutes, 60)
    suffix = "AM" if hours < 12 else "PM"
    hour12 = hours % 12 or 12
    return f"{hour12}:{mins:02d} {suffix}"


def _service_area(setting: dict, zip_rows: list) -> str:
    parts: list[str] = []
    if setting.get("isByRadius") in (1, True, "1") and setting.get("maxAvailableDist"):
        parts.append(f"Within {setting['maxAvailableDist']} miles")
    codes: list[str] = []
    raw_codes = setting.get("zipCodes") or ""
    if isinstance(raw_codes, str):
        codes.extend(code.strip() for code in raw_codes.split(",") if code.strip())
    places: list[str] = []
    for row in zip_rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("zipCode") or "").strip()
        if code and code not in codes:
            codes.append(code)
        place = str(row.get("placeName") or "").strip()
        state = str(row.get("stateAbbreviation") or "").strip()
        label = f"{place}, {state}" if place and state else place
        if label and label not in places:
            places.append(label)
    if places or codes:
        place_text = "; ".join(places)
        zip_text = ", ".join(codes)
        if place_text and zip_text:
            parts.append(f"{place_text} ({zip_text})")
        else:
            parts.append(place_text or zip_text)
    elif setting.get("serviceAreaEnable") in (1, True, "1"):
        parts.append("Service area enabled")
    return "; ".join(parts)


def _accepts_new(blob: str, setting: dict, accepted: object) -> bool | None:
    if NOT_ACCEPTING_NEW.search(blob):
        return False
    if ACCEPTING_NEW.search(blob):
        return True
    values: list[int] = []
    if setting.get("acceptClient") is not None:
        try:
            values.append(int(setting["acceptClient"]))
        except (TypeError, ValueError):
            pass
    rows = _dict(accepted).get("acceptCustomerTypes") if isinstance(accepted, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and row.get("acceptCustomerType") is not None:
                try:
                    values.append(int(row["acceptCustomerType"]))
                except (TypeError, ValueError):
                    continue
    # MoeGo's booking payload uses 1 = new, 2 = existing only, 3 = both.
    if values and all(value == 2 for value in values):
        return False
    if any(value in {1, 3} for value in values):
        return True
    return None


def _deposit(setting: dict, blob: str) -> str:
    parts: list[str] = []
    deposit_type = setting.get("depositType")
    if deposit_type in (1, "1") and setting.get("depositPercentage"):
        parts.append(f"Deposit {setting['depositPercentage']}%")
    elif deposit_type in (2, "2") and setting.get("depositAmount"):
        parts.append(f"Deposit ${setting['depositAmount']}")
    if setting.get("enableNoShowFee") in (1, True, "1"):
        parts.append(f"No-show fee ${setting.get('noShowFee')}")
    policy = str(setting.get("cancellationPolicy") or "").strip()
    if policy:
        parts.append(policy)
    lowered = " ".join(parts).lower()
    if re.search(r"\bdeposit\b", blob, re.I) and "deposit" not in lowered:
        parts.append("Mentions a deposit in the public booking text")
    if re.search(r"no[-\s]?show", blob, re.I) and "no-show" not in lowered:
        parts.append("Mentions a no-show policy in the public booking text")
    return "; ".join(parts)


def _types(services: list[dict], care_types: dict, item_types: dict, text: str) -> set[str]:
    counts: dict[str, int] = {}
    found: set[str] = set()
    for raw in item_types.get("serviceItemTypes") or []:
        name = ITEM_TYPES.get(int(raw)) if str(raw).isdigit() or isinstance(raw, int) else None
        if name:
            found.add(name)
    for care in care_types.get("bookingCareTypes") or []:
        if not isinstance(care, dict):
            continue
        label = str(care.get("name") or "")
        item = care.get("serviceItemType")
        try:
            mapped = ITEM_TYPES.get(int(item)) if item is not None else None
        except (TypeError, ValueError):
            mapped = None
        if mapped and mapped != "evaluation":
            found.add(mapped)
            counts[mapped] = counts.get(mapped, 0) + 1
        for type_name, pattern in KEYWORD_TYPES:
            if pattern.search(label):
                found.add(type_name)
    for type_name, pattern in KEYWORD_TYPES:
        if pattern.search(text):
            found.add(type_name)
    if "mobile" in found and MOBILE_STOPPED.search(text):
        found.discard("mobile")
    if not found and services:
        found.add("grooming")
    return found


def _primary_type(types: set[str], services: list[dict]) -> str:
    del services
    for name in ("grooming", "boarding", "daycare", "training", "walking", "mobile", "evaluation"):
        if name in types:
            return name
    return ""


def email_is_generic(email: str) -> bool:
    return bool(email) and is_generic_email(email)
