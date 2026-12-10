"""Open public MoeGo booking pages and save the JSON those pages load."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from sqlmodel import select

from moego_leads.browser import chromium_launch_args
from moego_leads.config import Config
from moego_leads.db import as_utc, finish_run, is_fresh, session_scope, start_run, utcnow
from moego_leads.models import Candidate, RawSnapshot
from moego_leads.polite import DomainStopped, RateLimiter, response_is_block
from moego_leads.verify.capture import (
    bucket_for,
    classify_capture,
    payload_is_sensitive,
    redact_private_fields,
)

logger = logging.getLogger(__name__)


def verify(config: Config, limit: int = 200, force: bool = False) -> dict:
    verify_cfg = config.section("verify")
    days = int(verify_cfg.get("skip_if_checked_within_days") or 14)
    politeness = config.section("politeness")
    limiter = RateLimiter(
        min_interval=float(politeness.get("min_interval_seconds") or 2.5),
        jitter=float(politeness.get("jitter_seconds") or 1),
        max_consecutive_blocks=int(politeness.get("stop_after_consecutive_blocks") or 3),
        backoff_base=float(politeness.get("backoff_base_seconds") or 2),
    )
    stats = {"checked": 0, "active": 0, "inactive": 0, "error": 0, "skipped_fresh": 0, "stopped": False}
    with session_scope(config) as session:
        run = start_run(session, "verify")
        rows = list(session.exec(select(Candidate)).all())
        due: list[Candidate] = []
        for row in sorted(rows, key=_sort_key):
            if not force and is_fresh(row.last_checked_at, days):
                stats["skipped_fresh"] += 1
                continue
            due.append(row)
            if limit > 0 and len(due) >= limit:
                break
        logger.info("Verifying %s booking pages", len(due))
        if due:
            try:
                results = asyncio.run(_verify_all(config, limiter, due))
            except DomainStopped as exc:
                logger.error("%s", exc)
                stats["stopped"] = True
                results = []
            by_id = {row.id: row for row in due}
            for result in results:
                row = by_id.get(result["candidate_id"])
                if row is None:
                    continue
                _apply_result(session, config, row, result)
                stats["checked"] += 1
                status = result["status"]
                if status in stats:
                    stats[status] += 1
                if result.get("stopped"):
                    stats["stopped"] = True
                    logger.error("Stopping verify. Remaining pages were not opened.")
                    break
        finish_run(session, run, stats)
    logger.info(
        "Verify finished: %s active, %s inactive, %s errors",
        stats["active"],
        stats["inactive"],
        stats["error"],
    )
    return stats


def _sort_key(row: Candidate) -> tuple:
    checked = as_utc(row.last_checked_at)
    stamp = checked.timestamp() if checked else 0
    return (row.status != "pending", stamp, row.id or 0)


def _apply_result(session, config: Config, row: Candidate, result: dict) -> None:
    now = utcnow()
    row.status = result["status"]
    row.last_checked_at = now
    row.last_error = result.get("error")
    if result.get("final_url"):
        row.booking_url = result["final_url"] if result["status"] == "active" else row.booking_url
    session.add(row)
    if result.get("bundle") is not None:
        path = _write_bundle(config, row.slug_key, result["bundle"])
        snapshot = session.exec(select(RawSnapshot).where(RawSnapshot.slug_key == row.slug_key)).first()
        if snapshot is None:
            snapshot = RawSnapshot(slug_key=row.slug_key, fetched_at=now)
        snapshot.fetched_at = now
        snapshot.json_path = str(path)
        snapshot.http_status = int(result.get("http_status") or 0)
        snapshot.title = (result.get("title") or "")[:300]
        session.add(snapshot)
    session.commit()


def _write_bundle(config: Config, slug_key: str, bundle: dict) -> object:
    directory = config.raw_dir
    directory.mkdir(parents=True, exist_ok=True)
    safe = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in slug_key)
    path = directory / f"{safe}.json"
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


async def _verify_all(config: Config, limiter: RateLimiter, rows: list[Candidate]) -> list[dict]:
    from playwright.async_api import async_playwright

    concurrency = max(1, int(config.section("politeness").get("max_concurrency_moego") or 2))
    semaphore = asyncio.Semaphore(concurrency)
    results: list[dict] = []
    stop = asyncio.Event()

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(
                headless=True,
                args=chromium_launch_args(),
            )
        except Exception as exc:
            message = str(exc)
            if "Executable doesn't exist" in message or "browserType.launch" in message:
                logger.error("Chromium is not installed. Run: python -m playwright install chromium")
            raise

        async def one(row: Candidate) -> None:
            if stop.is_set():
                return
            async with semaphore:
                if stop.is_set():
                    return
                result = await _verify_page(config, limiter, browser, row)
                results.append(result)
                if result.get("stopped"):
                    stop.set()

        await asyncio.gather(*(one(row) for row in rows))
        await browser.close()
    return results


async def _verify_page(config: Config, limiter: RateLimiter, browser, row: Candidate) -> dict:
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    verify_cfg = config.section("verify")
    domain = _page_domain(row.booking_url)
    result = {
        "candidate_id": row.id,
        "status": "error",
        "error": None,
        "http_status": 0,
        "title": "",
        "final_url": row.booking_url,
        "bundle": None,
        "stopped": False,
    }
    try:
        await limiter.wait_async(domain)
    except DomainStopped:
        result["error"] = f"stopped:{domain}"
        result["stopped"] = True
        return result

    context = await browser.new_context(user_agent=config.user_agent, locale="en-US")
    page = await context.new_page()
    captured: dict[str, object] = {}

    async def on_response(response) -> None:
        bucket = bucket_for(response.url)
        if bucket is None:
            return
        try:
            payload = await response.json()
        except Exception:
            return
        if payload_is_sensitive(payload):
            logger.info("Skipped a sensitive response from %s", response.url.split("?")[0])
            return
        captured[bucket] = payload

    page.on("response", on_response)
    try:
        response = await page.goto(
            row.booking_url,
            wait_until="domcontentloaded",
            timeout=int(verify_cfg.get("navigation_timeout_ms") or 45000),
        )
        try:
            await page.wait_for_load_state(
                "networkidle",
                timeout=int(verify_cfg.get("network_idle_timeout_ms") or 15000),
            )
        except PlaywrightTimeout:
            logger.info("Network idle timed out for %s; using what the page already loaded", row.slug)
        for _ in range(8):
            if "business_info" in captured or "preference" in captured:
                break
            await page.wait_for_timeout(500)
        title = await page.title()
        body_text = ""
        try:
            body_text = await page.inner_text("body")
        except Exception:
            body_text = ""
        meta = await page.evaluate(
            """() => {
                const content = (selector) => {
                    const el = document.querySelector(selector);
                    return el ? (el.content || "") : "";
                };
                return {
                    og_image: content('meta[property="og:image"]'),
                    description: content('meta[property="description"]') || content('meta[name="description"]'),
                    links: Array.from(document.querySelectorAll("a"))
                        .map((anchor) => anchor.href)
                        .filter(Boolean)
                        .slice(0, 100)
                };
            }"""
        )
        status = response.status if response is not None else 0
        limit = int(verify_cfg.get("body_text_limit") or 12000)
        excerpt = (body_text or "")[:limit]
        blocked = status in {403, 429} or (
            status != 200 and response_is_block(status, f"{title}\n{excerpt[:800]}")
        )
        if not blocked and status in {403, 429}:
            blocked = True
        bundle = {
            "slug": row.slug,
            "booking_url": row.booking_url,
            "final_url": page.url,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "http_status": status,
            "title": title,
            "meta_description": (meta or {}).get("description") or "",
            "og_image": (meta or {}).get("og_image") or "",
            "links": (meta or {}).get("links") or [],
            "body_text": excerpt,
            "blocked": blocked and "preference" not in captured and "business_info" not in captured,
            "responses": redact_private_fields(captured),
        }
        # A normal profile means this page view worked, even if an ad request failed.
        if bundle["blocked"]:
            limiter.note_block(domain)
            result["error"] = "blocked"
            result["stopped"] = limiter.stopped(domain)
        else:
            limiter.note_success(domain)
        result["bundle"] = bundle
        result["http_status"] = status
        result["title"] = title
        result["final_url"] = page.url
        result["status"] = classify_capture(bundle)
        if result["status"] == "error" and not result["error"]:
            result["error"] = "Could not confirm an active booking page"
    except DomainStopped:
        result["error"] = f"stopped:{domain}"
        result["stopped"] = True
    except PlaywrightTimeout:
        result["error"] = "timeout"
        logger.warning("Timed out opening %s", row.booking_url)
    except Exception as exc:
        result["error"] = str(exc)[:300]
        logger.warning("Failed to open %s: %s", row.booking_url, exc)
    finally:
        await context.close()
    return result


def _page_domain(url: str) -> str:
    from urllib.parse import urlparse

    return urlparse(url).netloc.lower() or "booking.moego.pet"
