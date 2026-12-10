"""Shared helpers for rate limits, robots.txt, and block detection."""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)

_SECRET_QUERY_KEYS = ("api_key", "apikey", "key", "token", "access_token", "subscription")

BLOCK_MARKERS = (
    "captcha",
    "cf-challenge",
    "cf-browser-verification",
    "verify you are human",
    "unusual traffic",
    "bot protection",
    "pardon our interruption",
    "access denied",
    "just a moment",
)


class DomainStopped(Exception):
    """Raised when a host has blocked us often enough that we should stop."""

    def __init__(self, domain: str) -> None:
        super().__init__(f"Stopped requesting {domain} after repeated blocks")
        self.domain = domain


class RateLimiter:
    """Space out requests per host. One page view counts as one turn."""

    def __init__(
        self,
        min_interval: float,
        jitter: float,
        max_consecutive_blocks: int,
        backoff_base: float,
    ) -> None:
        self.min_interval = min_interval
        self.jitter = jitter
        self.max_consecutive_blocks = max_consecutive_blocks
        self.backoff_base = backoff_base
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._blocks: dict[str, int] = {}
        self._stopped: set[str] = set()

    def stopped(self, domain: str) -> bool:
        with self._lock:
            return domain in self._stopped

    def wait(self, domain: str) -> None:
        with self._lock:
            if domain in self._stopped:
                raise DomainStopped(domain)
            now = time.monotonic()
            scheduled = self._next.get(domain, now)
            delay = max(0.0, scheduled - now)
            gap = self.min_interval + random.uniform(0, self.jitter)
            self._next[domain] = max(now, scheduled) + gap
        if delay:
            time.sleep(delay)

    async def wait_async(self, domain: str) -> None:
        await asyncio.to_thread(self.wait, domain)

    def note_success(self, domain: str) -> None:
        with self._lock:
            self._blocks[domain] = 0

    def note_block(self, domain: str) -> bool:
        """Record a block. Return True when this host should be abandoned."""
        with self._lock:
            count = self._blocks.get(domain, 0) + 1
            self._blocks[domain] = count
            if count >= self.max_consecutive_blocks:
                self._stopped.add(domain)
                return True
            return False

    def backoff_seconds(self, attempt: int) -> float:
        return min(60.0, self.backoff_base * (2**attempt)) + random.uniform(0, self.jitter)


def redact_url(url: str) -> str:
    """Hide API keys before a URL is written to a log."""
    parsed = urlparse(url)
    pairs = []
    changed = False
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if any(secret in key.lower() for secret in _SECRET_QUERY_KEYS):
            pairs.append((key, "***"))
            changed = True
        else:
            pairs.append((key, value))
    if not changed:
        return url
    return urlunparse(parsed._replace(query=urlencode(pairs)))


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "unknown"


def response_is_block(status: int, body_excerpt: str) -> bool:
    if status in {401, 403, 429}:
        return True
    excerpt = (body_excerpt or "").lower()
    return any(marker in excerpt for marker in BLOCK_MARKERS)


def polite_get(
    client: httpx.Client,
    limiter: RateLimiter,
    url: str,
    *,
    max_retries: int,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response | None:
    """GET one URL. Retry 5xx with backoff. Stop the host after repeated blocks.

    A normal 404 is returned to the caller. None means the request was given
    up or the host was stopped. This function never changes identity or tries
    to solve a challenge.
    """
    domain = domain_of(url)
    for attempt in range(max_retries + 1):
        try:
            limiter.wait(domain)
        except DomainStopped:
            logger.error("Not requesting %s; %s is stopped", url, domain)
            return None
        try:
            response = client.get(url, headers=extra_headers)
        except httpx.HTTPError as exc:
            logger.warning("Request error for %s: %s", redact_url(url), exc)
            if attempt >= max_retries:
                return None
            time.sleep(limiter.backoff_seconds(attempt))
            continue

        excerpt = ""
        content_type = response.headers.get("content-type", "")
        if "text" in content_type or "json" in content_type or "html" in content_type:
            excerpt = response.text[:800]
        if response.status_code in {403, 429} or (
            response.status_code != 404 and response_is_block(response.status_code, excerpt)
        ):
            stopped = limiter.note_block(domain)
            logger.warning(
                "Block from %s (HTTP %s) on %s. Consecutive blocks now count toward a stop.",
                domain,
                response.status_code,
                redact_url(url),
            )
            if stopped or attempt >= max_retries:
                if stopped:
                    logger.error(
                        "Stopping further requests to %s. Not retrying with a different identity.",
                        domain,
                    )
                return None
            time.sleep(limiter.backoff_seconds(attempt))
            continue
        if response.status_code >= 500:
            logger.warning(
                "HTTP %s from %s (attempt %s)",
                response.status_code,
                redact_url(url),
                attempt + 1,
            )
            if attempt >= max_retries:
                return None
            time.sleep(limiter.backoff_seconds(attempt))
            continue
        limiter.note_success(domain)
        return response
    return None


class RobotsCache:
    """Honor robots.txt. A missing or unreadable file is treated as allow."""

    def __init__(self, client: httpx.Client, limiter: RateLimiter, user_agent: str, enabled: bool) -> None:
        self.client = client
        self.limiter = limiter
        self.user_agent = user_agent
        self.enabled = enabled
        self._parsers: dict[str, RobotFileParser | None] = {}

    def allowed(self, url: str) -> bool:
        if not self.enabled:
            return True
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._parsers:
            self._parsers[origin] = self._load(origin)
        return self._parsers[origin].can_fetch(self.user_agent, url)

    def _load(self, origin: str) -> RobotFileParser:
        robots_url = origin.rstrip("/") + "/robots.txt"
        parser = RobotFileParser()
        try:
            response = polite_get(
                self.client,
                self.limiter,
                robots_url,
                max_retries=1,
            )
        except DomainStopped:
            parser.disallow_all = True
            return parser
        if response is None:
            # Could not check the policy, so do not fetch the site.
            parser.disallow_all = True
            logger.info("Could not read %s; skipping that site", robots_url)
            return parser
        if response.status_code >= 400:
            parser.allow_all = True
            return parser
        parser.parse(response.text.splitlines())
        # parse() alone leaves last_checked unset, and can_fetch() then denies
        # every URL. Mark the parser as loaded.
        parser.last_checked = time.time()
        return parser
