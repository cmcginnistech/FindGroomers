"""Turn slugs and URLs into deduplicated discovery hits."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

RESERVED_SLUGS = {
    "book",
    "landing",
    "membership",
    "package",
    "company",
    "ol",
    "api",
    "client",
    "business",
    "www",
    "booking",
}

BOOKING_HOSTS = ("booking.moego.pet",)
ONLINE_SUFFIX = ".moego.online"


@dataclass(frozen=True)
class DiscoveryHit:
    slug: str
    booking_url: str
    sources: tuple[str, ...]

    @property
    def key(self) -> str:
        return self.slug.casefold()


def booking_url_for_slug(slug: str) -> str:
    return f"https://booking.moego.pet/ol/landing?name={slug}"


def is_slug(value: str) -> bool:
    if not value or value.casefold() in RESERVED_SLUGS:
        return False
    if len(value) < 2 or len(value) > 120:
        return False
    if not value[0].isalnum():
        return False
    return all(char.isalnum() or char in {"_", "-"} for char in value)


def prefer_slug(current: str, new: str) -> str:
    """Keep the more readable casing when two hits are the same business."""
    if current.casefold() != new.casefold():
        return current

    def rank(value: str) -> tuple[int, int, int]:
        has_upper = any(char.isupper() for char in value)
        has_lower = any(char.islower() for char in value)
        mixed = has_upper and has_lower
        return (int(mixed), int(has_upper), len(value))

    return new if rank(new) > rank(current) else current


def prefer_url(current: str, new: str, slug: str) -> str:
    def rank(url: str) -> tuple[int, int, int]:
        parsed = urlparse(url)
        query_name = unquote((parse_qs(parsed.query).get("name") or [""])[0])
        exact_name = int(query_name == slug)
        host = parsed.netloc.lower()
        is_booking = int(host == "booking.moego.pet" and "/ol/landing" in parsed.path)
        is_moego = int(host.endswith("moego.pet") or host.endswith("moego.online"))
        return (exact_name, is_booking, is_moego)

    return new if rank(new) > rank(current) else current


def _hit(slug: str, url: str, source: str) -> DiscoveryHit | None:
    if not is_slug(slug):
        return None
    return DiscoveryHit(slug=slug, booking_url=url, sources=(source,) if source else ())


def hits_from_text(value: str, source: str, *, allow_bare: bool = False) -> list[DiscoveryHit]:
    """Extract booking slugs from a line, URL, or snippet.

    Bare words are slugs only when allow_bare is set (seed lines). Page text
    is not scanned for bare words, so ordinary copy cannot become a lead.
    """
    text = (value or "").strip()
    if not text:
        return []
    hits: list[DiscoveryHit] = []
    seen: set[str] = set()

    def add(hit: DiscoveryHit | None) -> None:
        if hit is None or hit.key in seen:
            return
        seen.add(hit.key)
        hits.append(hit)

    if allow_bare and "://" not in text and "moego." not in text.lower() and "/" not in text:
        add(_hit(text, booking_url_for_slug(text), source))
        return hits

    # Find URL-like tokens, then also scan the raw string for name= and /ol/ paths.
    tokens = text.replace("<", " ").replace(">", " ").replace('"', " ").replace("'", " ").split()
    candidates = list(tokens)
    if "://" in text or "moego." in text.lower():
        candidates.append(text)

    for token in candidates:
        cleaned = token.strip("()[]{}.,;")
        add_from_url(cleaned, source, add)

    return hits


def add_from_url(token: str, source: str, add) -> None:
    if not token:
        return
    original = token
    if token.startswith("//"):
        token = "https:" + token
    elif "moego." in token.lower() and "://" not in token:
        token = "https://" + token.lstrip("/")
    if "://" not in token:
        return
    parsed = urlparse(token)
    host = parsed.netloc.lower()
    if host.endswith(ONLINE_SUFFIX):
        label = host[: -len(ONLINE_SUFFIX)]
        if "." not in label:
            add(_hit(label, f"https://{host}/", source))
    query = parse_qs(parsed.query)
    for raw_name in query.get("name") or []:
        slug = unquote(raw_name).strip()
        add(_hit(slug, booking_url_for_slug(slug), source))
    parts = [part for part in parsed.path.split("/") if part]
    # /ol/{slug}/landing and /ol/{slug}/book
    if len(parts) >= 3 and parts[0].lower() == "ol" and parts[2].lower() in {"book", "landing", "membership", "package"}:
        add(_hit(parts[1], booking_url_for_slug(parts[1]), source))
    if "moego." not in original.lower() and "moego." not in token.lower():
        return


def dedupe_hits(hits: list[DiscoveryHit]) -> list[DiscoveryHit]:
    merged: dict[str, DiscoveryHit] = {}
    sources: dict[str, list[str]] = {}
    for hit in hits:
        if not hit.slug:
            continue
        key = hit.key
        if key not in merged:
            merged[key] = hit
            sources[key] = [source for source in hit.sources if source]
            continue
        current = merged[key]
        slug = prefer_slug(current.slug, hit.slug)
        url = prefer_url(current.booking_url, hit.booking_url, slug)
        merged[key] = DiscoveryHit(slug=slug, booking_url=url, sources=current.sources)
        for source in hit.sources:
            if source and source not in sources[key]:
                sources[key].append(source)
    results: list[DiscoveryHit] = []
    for key, hit in merged.items():
        results.append(DiscoveryHit(slug=hit.slug, booking_url=hit.booking_url, sources=tuple(sources[key])))
    return results
