"""Discover candidate MoeGo booking pages."""

from __future__ import annotations

import logging

import httpx

from moego_leads.config import Config
from moego_leads.db import finish_run, session_scope, start_run, utcnow
from moego_leads.discover.normalize import dedupe_hits
from moego_leads.discover.sources import (
    SearchClient,
    collect_commoncrawl_hits,
    load_seed_hits,
    reverse_lookup_hits,
)
from moego_leads.discover.store import save_hits
from moego_leads.polite import DomainStopped, RateLimiter

logger = logging.getLogger(__name__)

SOURCE_ORDER = ("seeds", "commoncrawl", "search", "reverse")


def discover(config: Config, states: list[str] | None = None, sources: list[str] | None = None) -> dict:
    selected = [name for name in SOURCE_ORDER if sources is None or name in sources]
    politeness = config.section("politeness")
    limiter = RateLimiter(
        min_interval=float(politeness.get("min_interval_seconds") or 2.5),
        jitter=float(politeness.get("jitter_seconds") or 1),
        max_consecutive_blocks=int(politeness.get("stop_after_consecutive_blocks") or 3),
        backoff_base=float(politeness.get("backoff_base_seconds") or 2),
    )
    timeout = float(config.section("discover").get("commoncrawl_timeout_seconds") or 60)
    stats: dict[str, object] = {"sources": selected, "states": states or [], "by_source": {}}
    with session_scope(config) as session:
        run = start_run(session, "discover")
        collected = []
        offsite: list[str] = []
        with httpx.Client(
            headers={"User-Agent": config.user_agent},
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            if "seeds" in selected:
                seed_hits = load_seed_hits(config.seeds_path())
                collected.extend(seed_hits)
                stats["by_source"]["seeds"] = {"hits": len(seed_hits)}
            if "commoncrawl" in selected:
                try:
                    crawl_hits, crawl_meta = collect_commoncrawl_hits(config, client, limiter)
                except DomainStopped as exc:
                    logger.error("%s", exc)
                    stats["stopped_domain"] = exc.domain
                    crawl_hits, crawl_meta = [], {"crawls": 0, "index_errors": 1}
                crawl_hits = dedupe_hits(crawl_hits)
                collected.extend(crawl_hits)
                stats["by_source"]["commoncrawl"] = {
                    "hits": len(crawl_hits),
                    "crawls": crawl_meta.get("crawls", 0),
                    "index_errors": crawl_meta.get("index_errors", 0),
                }
            if "search" in selected:
                search = SearchClient(config, client, limiter)
                try:
                    search_hits = search.collect(states or [])
                except DomainStopped as exc:
                    logger.error("%s", exc)
                    search_hits = []
                    stats["stopped_domain"] = exc.domain
                collected.extend(search_hits)
                offsite = search.offsite_urls
                stats["by_source"]["search"] = {
                    "hits": len(search_hits),
                    "provider": search.provider or "unconfigured",
                    "offsite_pages": len(offsite),
                }
            if "reverse" in selected:
                try:
                    reverse_hits = reverse_lookup_hits(config, client, limiter, offsite)
                except DomainStopped as exc:
                    logger.error("%s", exc)
                    reverse_hits = []
                    stats["stopped_domain"] = exc.domain
                collected.extend(reverse_hits)
                stats["by_source"]["reverse"] = {"hits": len(reverse_hits), "pages_considered": len(offsite)}

        merged = dedupe_hits(collected)
        saved = save_hits(session, merged, utcnow())
        stats["unique_hits"] = len(merged)
        stats.update(saved)
        finish_run(session, run, stats)
    logger.info(
        "Discover finished: %s unique hits, %s new, %s updated",
        stats.get("unique_hits"),
        stats.get("inserted"),
        stats.get("updated"),
    )
    return stats
