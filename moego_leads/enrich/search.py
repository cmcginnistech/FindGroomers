"""Find a business website or social page with a search API. Never invent an email."""

from __future__ import annotations

import logging
import re
from urllib.parse import quote_plus, urlparse

import httpx

from moego_leads.config import Config
from moego_leads.polite import RateLimiter, polite_get

logger = logging.getLogger(__name__)

SKIP_AS_WEBSITE = (
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "linkedin.com",
    "yelp.com",
    "yellowpages.com",
    "mapquest.com",
    "bbb.org",
    "thumbtack.com",
    "nextdoor.com",
    "groupon.com",
    "angi.com",
    "moego.pet",
    "moego.online",
    "google.com",
    "goo.gl",
    "youtube.com",
)


def search_public_presence(
    config: Config,
    client: httpx.Client,
    limiter: RateLimiter,
    business_name: str,
    city: str,
) -> dict:
    provider = config.search_provider()
    empty = {"website": "", "confidence": "", "social": {}, "provider": provider or ""}
    if not provider or not business_name.strip():
        return empty
    query = f'"{business_name.strip()}"'
    if city.strip():
        query += f' "{city.strip()}"'
    query += " grooming"
    results = _search(config, client, limiter, provider, query)
    website = ""
    confidence = ""
    social: dict[str, str] = {}
    for result in results:
        url = result.get("url") or ""
        title = result.get("title") or ""
        if not url:
            continue
        level = match_confidence(business_name, city, title, url)
        kind = _social_kind(url)
        if kind:
            if level in {"high", "medium"} and kind not in social:
                social[kind] = url
            continue
        if _skip_as_website(url):
            continue
        if not website and level in {"high", "medium"}:
            website = url
            confidence = level
    return {"website": website, "confidence": confidence, "social": social, "provider": provider}


def match_confidence(name: str, city: str, title: str, url: str) -> str:
    haystack = f"{title} {url}".lower()
    name_l = re.sub(r"\s+", " ", name.lower()).strip()
    city_l = city.lower().strip()
    if not name_l:
        return "low"
    exact = name_l in haystack
    words = [word for word in re.split(r"[^a-z0-9]+", name_l) if len(word) > 3]
    words_hit = bool(words) and all(word in haystack for word in words)
    city_hit = (not city_l) or city_l in haystack
    if exact and city_hit:
        return "high"
    if words_hit and city_hit:
        return "medium"
    return "low"


def _search(config: Config, client: httpx.Client, limiter: RateLimiter, provider: str, query: str) -> list[dict]:
    retries = int(config.section("politeness").get("max_retries") or 2)
    if provider == "serpapi":
        url = (
            "https://serpapi.com/search.json"
            f"?engine=google&q={quote_plus(query)}&api_key={config.serpapi_key}&num=10&hl=en&gl=us"
        )
        response = polite_get(client, limiter, url, max_retries=retries)
    else:
        url = f"https://api.search.brave.com/res/v1/web/search?q={quote_plus(query)}&count=10"
        response = polite_get(
            client,
            limiter,
            url,
            max_retries=retries,
            extra_headers={"X-Subscription-Token": config.brave_key, "Accept": "application/json"},
        )
    if response is None or response.status_code != 200:
        return []
    payload = response.json()
    if provider == "serpapi":
        return [
            {"url": item.get("link") or "", "title": item.get("title") or ""}
            for item in payload.get("organic_results") or []
        ]
    return [
        {"url": item.get("url") or "", "title": item.get("title") or ""}
        for item in (payload.get("web") or {}).get("results") or []
    ]


def _social_kind(url: str) -> str:
    host = _host(url)
    for domain, kind in (
        ("instagram.com", "instagram"),
        ("facebook.com", "facebook"),
        ("tiktok.com", "tiktok"),
        ("yelp.com", "yelp"),
    ):
        if host == domain or host.endswith("." + domain):
            return kind
    if "google." in host and "/maps" in url:
        return "google"
    return ""


def _skip_as_website(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in SKIP_AS_WEBSITE)


def _host(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host
