"""Find public business emails and phone numbers in text."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.IGNORECASE)
PHONE_RE = re.compile(
    r"(?:\+?1[\s.\-]?)?(?:\(\d{3}\)|\d{3})[\s.\-]?\d{3}[\s.\-]?\d{4}\b"
)
GENERIC_PREFIXES = {
    "info",
    "hello",
    "booking",
    "contact",
    "office",
    "support",
    "admin",
    "appointments",
    "appointment",
    "grooming",
    "salon",
    "hi",
    "team",
    "mail",
    "sales",
    "schedule",
}
DENY_EMAIL_DOMAINS = {
    "moego.pet",
    "moego.online",
    "sentry.io",
    "example.com",
    "schema.org",
    "wixpress.com",
    "googleapis.com",
    "gstatic.com",
    "cloudflare.com",
    "mysite.com",
}
DENY_PREFIXES = {"no-reply", "noreply", "donotreply", "do-not-reply"}


def extract_emails(text: str) -> list[str]:
    found: list[str] = []
    for match in EMAIL_RE.findall(text or ""):
        email = match.strip().strip(".").lower()
        if email not in found and _email_ok(email):
            found.append(email)
    return found


def extract_phones(text: str) -> list[str]:
    found: list[str] = []
    for match in PHONE_RE.findall(text or ""):
        phone = normalize_phone(match)
        if phone and phone not in found:
            found.append(phone)
    return found


def normalize_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    if len(set(digits)) == 1:
        return None
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


def is_generic_email(email: str) -> bool:
    local = email.split("@", 1)[0].lower()
    return local in GENERIC_PREFIXES


def prefer_generic_email(emails: list[str]) -> str:
    for email in emails:
        if is_generic_email(email):
            return email
    return emails[0] if emails else ""


def _email_ok(email: str) -> bool:
    if email.count("@") != 1:
        return False
    local, domain = email.split("@")
    if not local or "." not in domain:
        return False
    if local in DENY_PREFIXES:
        return False
    if any(part in DENY_EMAIL_DOMAINS for part in _domain_suffixes(domain)):
        return False
    if any(local.endswith(ext) or domain.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")):
        return False
    return True


def _domain_suffixes(domain: str) -> set[str]:
    parts = domain.lower().split(".")
    return {".".join(parts[index:]) for index in range(len(parts) - 1)}
