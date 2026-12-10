"""Discovery sources: seeds, Common Crawl, search APIs, and embed pages."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from moego_leads.config import Config
from moego_leads.discover.normalize import DiscoveryHit, dedupe_hits, hits_from_text
from moego_leads.polite import RateLimiter, RobotsCache, polite_get

logger = logging.getLogger(__name__)

CDX_INFO = "https://index.commoncrawl.org/collinfo.json"
# Query the page path, not "?name=". The name= prefix makes the Common Crawl
# index time out, and so does splitting it by the next letter. The path
# prefix returns the booking URLs, including ones whose name= param is not first.
HTML_PREFIXES = (
    "booking.moego.pet/ol/landing",
    "booking.moego.pet/ol/book",
)


def load_seed_hits(path: Path) -> list[DiscoveryHit]:
    if not path.exists():
        logger.warning("Seed file not found: %s", path)
        return []
    hits: list[DiscoveryHit] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        hits.extend(hits_from_text(stripped, "seeds", allow_bare=True))
    return dedupe_hits(hits)


def build_search_queries(
    states: list[str],
    cities_by_state: dict[str, list[str]],
    footprints: list[str],
    keywords: list[str],
    cap: int,
) -> list[str]:
    queries: list[str] = []
    for footprint in footprints:
        _append_query(queries, footprint, cap)
        if len(queries) >= cap:
            return queries[:cap]
    for state in states:
        code = state.upper()
        for keyword in keywords:
            _append_query(queries, f'"booking.moego.pet" "{keyword}" {code}', cap)
            _append_query(queries, f'"Powered by MoeGo" "{keyword}" {code}', cap)
            if len(queries) >= cap:
                return queries[:cap]
        for city in cities_by_state.get(code, []):
            for keyword in keywords:
                _append_query(queries, f'"booking.moego.pet" "{keyword}" "{city}" {code}', cap)
                if len(queries) >= cap:
                    return queries[:cap]
    return queries[:cap]


def _append_query(queries: list[str], query: str, cap: int) -> None:
    if len(queries) < cap and query not in queries:
        queries.append(query)


def hits_from_cdx_records(records: Iterable[dict], source: str = "commoncrawl") -> list[DiscoveryHit]:
    hits: list[DiscoveryHit] = []
    for record in records:
        status = str(record.get("status") or "")
        mime = str(record.get("mime") or record.get("mime-detected") or "")
        if status and status != "200":
            continue
        if mime and "html" not in mime.lower():
            continue
        url = str(record.get("url") or "")
        hits.extend(hits_from_text(url, source, allow_bare=False))
    return hits


def parse_cdx_body(text: str) -> tuple[list[dict], int | None]:
    """Return capture rows and, for a showNumPages response, the page count."""
    body = (text or "").strip()
    if not body:
        return [], 0
    if body.startswith("{") and "\n" not in body:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            if "pages" in payload:
                return [], int(payload.get("pages") or 0)
            if "message" in payload:
                return [], 0
    records: list[dict] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records, None


def hits_from_html(html: str, page_url: str, source: str = "reverse") -> list[DiscoveryHit]:
    soup = BeautifulSoup(html or "", "html.parser")
    blobs = [html or ""]
    for tag in soup.find_all(["a", "iframe", "script", "form", "link"]):
        for attr in ("href", "src", "action"):
            value = tag.get(attr)
            if isinstance(value, str) and value.strip():
                blobs.append(urljoin(page_url, value.strip()))
    hits: list[DiscoveryHit] = []
    for blob in blobs:
        hits.extend(hits_from_text(blob, source, allow_bare=False))
    return dedupe_hits(hits)


def collect_commoncrawl_hits(
    config: Config, client: httpx.Client, limiter: RateLimiter
) -> tuple[list[DiscoveryHit], dict]:
    discover = config.section("discover")
    crawl_count = int(discover.get("commoncrawl_crawls") or 3)
    max_pages = int(discover.get("commoncrawl_max_pages") or 2)
    split = bool(discover.get("commoncrawl_split_on_timeout", True))
    retries = int(discover.get("commoncrawl_retries") or 1)
    split_budget = 1 if split else 0
    meta: dict[str, int] = {"crawls": 0, "index_errors": 0}

    crawls = _crawl_ids(client, limiter, retries, crawl_count)
    if not crawls:
        logger.warning("Common Crawl index list was unavailable")
        meta["index_errors"] = 1
        return [], meta

    found: list[DiscoveryHit] = []
    for crawl_id in crawls:
        meta["crawls"] += 1
        api = f"https://index.commoncrawl.org/{crawl_id}-index"
        failures = 0
        for prefix in HTML_PREFIXES:
            prefix_hits, failed, did_split = _collect_prefix(
                client, limiter, api, prefix, max_pages, retries, split_budget > 0
            )
            if did_split:
                split_budget = 0
            if failed:
                meta["index_errors"] += 1
            failures = failures + 1 if failed else 0
            found.extend(prefix_hits)
            if failures >= 2:
                logger.error("Common Crawl kept returning errors for %s; leaving that crawl", crawl_id)
                break
    return found, meta


def _crawl_ids(client: httpx.Client, limiter: RateLimiter, retries: int, limit: int) -> list[str]:
    response = polite_get(client, limiter, CDX_INFO, max_retries=retries)
    if response is None or response.status_code != 200:
        return []
    try:
        rows = response.json()
    except json.JSONDecodeError:
        return []
    ids: list[str] = []
    for row in rows:
        if isinstance(row, dict) and row.get("id"):
            ids.append(str(row["id"]))
        if len(ids) >= limit:
            break
    return ids


def _collect_prefix(
    client: httpx.Client,
    limiter: RateLimiter,
    api: str,
    prefix: str,
    max_pages: int,
    retries: int,
    split_on_timeout: bool,
) -> tuple[list[DiscoveryHit], bool, bool]:
    records, failed = _fetch_prefix_records(client, limiter, api, prefix, max_pages, retries)
    if failed and not records and split_on_timeout and prefix.endswith("name="):
        logger.info("Splitting Common Crawl prefix %s after a timeout", prefix)
        split_hits: list[DiscoveryHit] = []
        split_failures = 0
        for character in "abcdefghijklmnopqrstuvwxyz0123456789":
            narrower = prefix + character
            nested, nested_failed = _fetch_prefix_records(
                client, limiter, api, narrower, max_pages=1, retries=1
            )
            split_hits.extend(hits_from_cdx_records(nested))
            split_failures = split_failures + 1 if nested_failed else 0
            if split_failures >= 3:
                logger.error("Stopping Common Crawl letter split after repeated failures")
                return split_hits, True, True
        return split_hits, False, True
    return hits_from_cdx_records(records), failed, False


def _fetch_prefix_records(
    client: httpx.Client,
    limiter: RateLimiter,
    api: str,
    prefix: str,
    max_pages: int,
    retries: int,
) -> tuple[list[dict], bool]:
    info = polite_get(
        client,
        limiter,
        _cdx_url(api, prefix, page=None, show_pages=True),
        max_retries=retries,
    )
    if info is None:
        return [], True
    if info.status_code == 404:
        return [], False
    _, page_count = parse_cdx_body(info.text)
    if page_count is None:
        records, _ = parse_cdx_body(info.text)
        return records, False
    if page_count <= 0:
        return [], False

    records: list[dict] = []
    for page in range(min(page_count, max_pages)):
        response = polite_get(
            client,
            limiter,
            _cdx_url(api, prefix, page=page, show_pages=False),
            max_retries=retries,
        )
        if response is None:
            return records, True
        page_records, _ = parse_cdx_body(response.text)
        records.extend(page_records)
    if page_count > max_pages:
        logger.info(
            "Common Crawl prefix %s has %s pages; reading %s",
            prefix,
            page_count,
            max_pages,
        )
    return records, False


def _cdx_url(api: str, prefix: str, page: int | None, show_pages: bool) -> str:
    from urllib.parse import urlencode

    params = {
        "url": prefix,
        "matchType": "prefix",
        "output": "json",
        "fl": "url,status,mime,timestamp",
        "filter": "=status:200",
    }
    if show_pages:
        params["showNumPages"] = "true"
    if page is not None:
        params["page"] = str(page)
    return f"{api}?{urlencode(params)}"


class SearchClient:
    def __init__(self, config: Config, client: httpx.Client, limiter: RateLimiter) -> None:
        self.config = config
        self.client = client
        self.limiter = limiter
        self.provider = config.search_provider()
        self.offsite_urls: list[str] = []

    def collect(self, states: list[str]) -> list[DiscoveryHit]:
        if not self.provider:
            logger.warning(
                "Search discovery skipped. Set SERPAPI_API_KEY or BRAVE_SEARCH_API_KEY to enable it."
            )
            return []
        discover = self.config.section("discover")
        queries = build_search_queries(
            states,
            self.config.locations(),
            [str(item) for item in discover.get("footprints") or []],
            [str(item) for item in discover.get("keywords") or []],
            int(discover.get("search_query_cap") or 30),
        )
        max_pages = int(discover.get("search_max_pages") or 1)
        hits: list[DiscoveryHit] = []
        for query in queries:
            if self.limiter.stopped(_search_domain(self.provider)):
                logger.error("Search provider is blocked; stopping search discovery")
                break
            for page in range(max_pages):
                results = self._search(query, page)
                if results is None:
                    break
                for result in results:
                    hits.extend(hits_from_text(result.get("url") or "", "search", allow_bare=False))
                    hits.extend(hits_from_text(result.get("snippet") or "", "search", allow_bare=False))
                    url = result.get("url") or ""
                    if url and not _is_moego_url(url):
                        self.offsite_urls.append(url)
        return dedupe_hits(hits)

    def _search(self, query: str, page: int) -> list[dict] | None:
        politeness = self.config.section("politeness")
        retries = int(politeness.get("max_retries") or 2)
        if self.provider == "serpapi":
            start = page * 10
            url = (
                "https://serpapi.com/search.json"
                f"?engine=google&q={_query_param(query)}&api_key={self.config.serpapi_key}"
                f"&num=10&start={start}&hl=en&gl=us"
            )
            response = polite_get(self.client, self.limiter, url, max_retries=retries)
            if response is None or response.status_code != 200:
                return None
            payload = response.json()
            if payload.get("error"):
                logger.warning("SerpAPI error: %s", payload.get("error"))
                return None
            rows = []
            for item in payload.get("organic_results") or []:
                rows.append(
                    {
                        "url": item.get("link") or "",
                        "title": item.get("title") or "",
                        "snippet": item.get("snippet") or "",
                    }
                )
            return rows
        offset = page * 10
        url = f"https://api.search.brave.com/res/v1/web/search?q={_query_param(query)}&count=10&offset={offset}"
        response = polite_get(
            self.client,
            self.limiter,
            url,
            max_retries=retries,
            extra_headers={
                "X-Subscription-Token": self.config.brave_key,
                "Accept": "application/json",
            },
        )
        if response is None or response.status_code != 200:
            return None
        payload = response.json()
        rows = []
        for item in (payload.get("web") or {}).get("results") or []:
            rows.append(
                {
                    "url": item.get("url") or "",
                    "title": item.get("title") or "",
                    "snippet": item.get("description") or "",
                }
            )
        return rows


def _query_param(query: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(query)


def _search_domain(provider: str) -> str:
    return "serpapi.com" if provider == "serpapi" else "api.search.brave.com"


def _is_moego_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return "moego.pet" in host or host.endswith("moego.online")


def reverse_lookup_hits(
    config: Config,
    client: httpx.Client,
    limiter: RateLimiter,
    page_urls: list[str],
) -> list[DiscoveryHit]:
    politeness = config.section("politeness")
    retries = int(politeness.get("max_retries") or 2)
    robots = RobotsCache(
        client,
        limiter,
        config.user_agent,
        enabled=bool(config.section("enrich").get("respect_robots", True)),
    )
    hits: list[DiscoveryHit] = []
    seen_pages: set[str] = set()
    for page_url in page_urls:
        if page_url in seen_pages or _is_moego_url(page_url):
            continue
        seen_pages.add(page_url)
        if not robots.allowed(page_url):
            logger.info("robots.txt disallows %s", page_url)
            continue
        response = polite_get(client, limiter, page_url, max_retries=retries)
        if response is None or response.status_code >= 400:
            continue
        content_type = response.headers.get("content-type", "")
        if content_type and "html" not in content_type and "text/" not in content_type:
            continue
        hits.extend(hits_from_html(response.text[:1_000_000], str(response.url), "reverse"))
    return dedupe_hits(hits)
