"""Fill the pitch-note template from config.yaml. No model call."""

from __future__ import annotations

KIND_LABELS = {
    "mobile": "Mobile groomer",
    "grooming": "Groomer",
    "boarding": "Boarding provider",
    "daycare": "Daycare provider",
    "training": "Trainer",
    "walking": "Walker",
    "evaluation": "Pet-care business",
}


def render_pitch(
    *,
    business_type: str,
    business_types: list[str],
    city: str,
    state: str,
    service_count: int,
    website: str,
    email: str,
    product: dict,
) -> str:
    types = set(business_types)
    if "mobile" in types:
        kind = "Mobile groomer"
    else:
        kind = KIND_LABELS.get(business_type, "Pet-care business")
    place = ", ".join(part for part in (city, state) if part) or "an unknown location"
    features = product.get("features") or {}
    extra = ""
    if not website:
        extra = ", no website"
        feature = features.get("no_website") or features.get("default") or ""
    elif "mobile" in types:
        feature = features.get("mobile") or features.get("default") or ""
    elif not email:
        extra = ", no public email"
        feature = features.get("no_email") or features.get("default") or ""
    elif service_count >= 15:
        feature = features.get("large_menu") or features.get("default") or ""
    else:
        feature = features.get("default") or ""
    summary = f"{kind} in {place}, {service_count} services, books via MoeGo{extra}"
    template = product.get("pitch_template") or "{summary} — pitch {product_name}: {feature}."
    return template.format(
        summary=summary,
        product_name=product.get("name") or "your app",
        feature=feature,
    )
