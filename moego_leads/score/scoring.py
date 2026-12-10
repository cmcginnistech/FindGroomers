"""Lead score from public business signals. Weights come from config.yaml."""

from __future__ import annotations


def compute_score(
    *,
    has_email: bool,
    has_phone: bool,
    has_website: bool,
    active: bool,
    service_count: int,
    staff_count: int,
    types: set[str] | list[str],
    has_social: bool,
    weights: dict,
) -> tuple[int, dict[str, int]]:
    kind = set(types)
    parts: dict[str, int] = {}

    def add(name: str, enabled: bool, weight_key: str | None = None) -> None:
        points = int(weights.get(weight_key or name) or 0)
        if enabled and points > 0:
            parts[name] = points

    add("email", has_email)
    add("phone", has_phone)
    add("website", has_website)
    add("active_booking", active)
    service_points = min(
        int(weights.get("service_cap") or 0),
        max(0, service_count) * int(weights.get("per_service") or 0),
    )
    staff_points = min(
        int(weights.get("staff_cap") or 0),
        max(0, staff_count) * int(weights.get("per_staff") or 0),
    )
    if service_points:
        parts["services"] = service_points
    if staff_points:
        parts["staff"] = staff_points
    if "mobile" in kind:
        add("mobile", True)
    elif "grooming" in kind:
        add("salon", True, "salon_only")
    if "boarding" in kind or "daycare" in kind:
        add("boarding_daycare", True)
    add("social", has_social)
    return min(100, sum(parts.values())), parts
