"""Read a business's own site for public contact details."""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from moego_leads.extract.contacts import extract_emails, extract_phones, is_generic_email
from moego_leads.extract.profile import clean_social, clean_website
from moego_leads.polite import RateLimiter, RobotsCache, polite_get

logger = logging.getLogger(__name__)

CONTACT_PATHS = ("/", "/contact", "/contact-us", "/about", "/about-us")


def fetch_site_contacts(
    client: httpx.Client,
    limiter: RateLimiter,
    robots: RobotsCache,
    website: str,
    *,
    max_retries: int,
) -> dict:
    """Fetch the homepage and common contact pages. Skip anything robots.txt disallows."""
    origin = _origin(website)
    if not origin:
        return _empty()
    emails: list[str] = []
    phones: list[str] = []
    social: dict[str, str] = {}
    embed = False
    fetched = 0
    for path in CONTACT_PATHS:
        url = origin if path == "/" else urljoin(origin + "/", path.lstrip("/"))
        if not robots.allowed(url):
            logger.info("robots.txt disallows %s", url)
            continue
        response = polite_get(client, limiter, url, max_retries=max_retries)
        if response is None:
            if limiter.stopped(_host(url)):
                break
            continue
        if response.status_code >= 400:
            continue
        content_type = response.headers.get("content-type", "")
        if content_type and "html" not in content_type:
            continue
        html = response.text[:1_000_000]
        fetched += 1
        embed = embed or page_uses_moego(html)
        text, mailtos, links = _visible(html, str(response.url))
        for email in extract_emails(text) + extract_emails(" ".join(mailtos)):
            if email not in emails:
                emails.append(email)
        for phone in extract_phones(text):
            if phone not in phones:
                phones.append(phone)
        for link in links:
            if link.lower().startswith("tel:"):
                for phone in extract_phones(link):
                    if phone not in phones:
                        phones.append(phone)
            kind = _link_kind(link)
            if kind and kind not in social:
                social[kind] = clean_social(kind, link) if kind != "google" else link
    generics = [email for email in emails if is_generic_email(email)]
    return {
        "emails": emails,
        "generic_emails": generics,
        "phones": phones,
        "social": social,
        "uses_moego_embed": embed,
        "pages_fetched": fetched,
    }


def page_uses_moego(html: str) -> bool:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup.find_all(["a", "iframe", "script", "form", "link"]):
        for attr in ("href", "src", "action"):
            value = str(tag.get(attr) or "").lower()
            if "booking.moego.pet" in value or "moego.pet/ol/" in value or ".moego.online" in value:
                return True
    return False


def _visible(html: str, page_url: str) -> tuple[str, list[str], list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    mailtos: list[str] = []
    links: list[str] = []
    for anchor in soup.find_all("a"):
        href = str(anchor.get("href") or "").strip()
        if not href:
            continue
        absolute = urljoin(page_url, href)
        links.append(absolute)
        if absolute.lower().startswith("mailto:"):
            mailtos.append(absolute)
    return text, mailtos, links


def _link_kind(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    for domain, kind in (
        ("facebook.com", "facebook"),
        ("instagram.com", "instagram"),
        ("tiktok.com", "tiktok"),
        ("yelp.com", "yelp"),
    ):
        if host == domain or host.endswith("." + domain):
            return kind
    if "google." in host and "/maps" in url:
        return "google"
    return ""


def _origin(website: str) -> str:
    cleaned = clean_website(website)
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _host(url: str) -> str:
    return urlparse(url).netloc.lower()


def _empty() -> dict:
    return {
        "emails": [],
        "generic_emails": [],
        "phones": [],
        "social": {},
        "uses_moego_embed": False,
        "pages_fetched": 0,
    }
