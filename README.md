# MoeGo lead finder

This tool finds pet-care businesses that publish a MoeGo booking page, saves the
business details a normal visitor can see, and exports a scored lead list.

It collects business contact information only. It does not collect customer or
pet records, it does not log into MoeGo, and it does not try to get around
CAPTCHAs, logins, or bot protection.

## Setup

Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m playwright install chromium
copy .env.example .env
```

Edit `config.yaml` before a real run:

- `identity.contact_email` (or `CONTACT_EMAIL` in `.env`) is sent in the User-Agent.
- `product.name` and `product.features` are inserted into the pitch notes.
- `locations.yaml` is the city list used when you pass `--states`.

Search discovery and website search stay off until you set one of these in `.env`:

- `SERPAPI_API_KEY`
- `BRAVE_SEARCH_API_KEY`

`HUNTER_API_KEY` is optional. When it is set, domain search keeps generic
addresses such as `info@` and `hello@`. Personal addresses from Hunter are discarded.

## Commands

```powershell
python -m moego_leads discover --states TX,FL,CA
python -m moego_leads verify --limit 200
python -m moego_leads extract
python -m moego_leads enrich
python -m moego_leads score
python -m moego_leads export --format csv,xlsx
python -m moego_leads run-all --states TX,FL,CA --limit 200
streamlit run dashboard.py
```

`discover --sources seeds,commoncrawl,search,reverse` runs a subset.
`--force` on `verify` and `enrich` ignores the "skip if checked within N days"
setting. Pages checked within `verify.skip_if_checked_within_days` (default 14)
are left alone on the next run.

Outputs:

- `data/leads.sqlite` — candidates, businesses, contacts, snapshots, runs
- `data/raw/<slug>.json` — public JSON captured from the booking page
- `data/exports/leads.csv` and `leads.xlsx` — one row per business, highest score first

Do-not-contact businesses are stored in the database and shown in the dashboard,
and they are omitted from every export.

## What each stage does

**Discover.** Seeds (`seeds.txt`), the Common Crawl CDX index
(`booking.moego.pet/ol/landing?name=` and `.../book?name=`), a search API
(SerpAPI or Brave, never a scraped Google results page), and a reverse check of
non-MoeGo pages that link to or embed `booking.moego.pet`. Slugs are
deduplicated without regard to case.

**Verify.** Playwright opens the public booking page, waits for the page to
load, and records JSON responses the page itself requests. Those responses are
how the live page rendered Sit Pretty Express Grooming. The parser reads:

- `business/info` for booking settings, service-area zips, and new-client text
- `business/preference` for name, phone, address, and social links
- `business/profile` for the public description and `businessEmail`
- `business/config` for hours (`workingHours` minutes from midnight) and the contact block
- `GetApplicableOfferings` for services (`showPrice` 0 hidden, 1 exact, 2 "Starting at")
- `ListBookingCareTypes` and service item types for grooming, boarding, daycare, training
- `bookOnline/zipcode` for the service-area cities

`ownerEmail` is not stored. It is an account field, not the address on the page.
Pet intake questions, customer records, payment methods, and analytics calls are
not saved. If the site blocks the browser, the run logs it and stops after
repeated blocks. It does not switch identities or retry through a workaround.

**Extract.** Turns the saved JSON into the business fields. Visible page text is
a fallback for the name, phone, and description.

**Enrich.** If a website is known, fetches the homepage, `/contact`, and `/about`
when `robots.txt` allows them. If no website is known and a search key is set,
searches `"<business name>" "<city>" grooming` and records match confidence.
An email is saved only when it is published on a page or returned as a generic
Hunter address. A page that embeds `booking.moego.pet` is flagged.

**Score.** 0–100 from the weights in `config.yaml`: email, phone, website,
active booking, service and staff counts, mobile versus salon, and social links.
Pitch notes use `product.pitch_template`.

## Dashboard

`streamlit run dashboard.py` filters by state, type, score, and email. Open a
business to read the fields and pitch note, then set a status
(`new`, `contacted`, `replied`, `not_interested`, `do_not_contact`) and notes.
That write goes back to SQLite. Checking "Do not contact" sets the flag that
exports honor.

**Capture leads** in the dashboard runs the same pipeline as `run-all`: discover,
open booking pages, extract, enrich, score, and export. On your own machine it
runs as soon as you click it. On the public hosted app it stays off until
`CAPTURE_PASSWORD` is set in the app's Secrets.

## Streamlit Community Cloud

Create the app at [share.streamlit.io](https://share.streamlit.io) with:

- Repository: `cmcginnistech/FindGroomers`
- Branch: `main`
- Main file path: `dashboard.py`

`requirements.txt` is what Community Cloud installs, including Playwright.
The first capture on the hosted app downloads Chromium, then opens booking pages
with the same delay as a local run.

Before the **Capture leads** button will run there, open the app on
share.streamlit.io, go to Settings → Secrets, and add:

```toml
CAPTURE_PASSWORD = "a long password you keep private"
CONTACT_EMAIL = "you@example.com"
```

Add `SERPAPI_API_KEY` or `BRAVE_SEARCH_API_KEY` in that same file only if you
want search discovery. Reboot the app after saving secrets. Enter the password
in the Capture leads panel.

The hosted app reads `data/leads.sqlite` from GitHub when it starts. Leads you
capture after that live until the app restarts. Download the database from the
panel and commit `data/leads.sqlite` when you want the next deploy to keep them.
`.env` and `data/raw/` stay off GitHub.

## Politeness

Defaults live in `config.yaml`:

- about one request every 2.5 seconds per site, plus jitter
- at most 2 booking pages open at once
- exponential backoff on HTTP 429 and 5xx
- stop requesting a host after repeated blocks
- an honest User-Agent that includes your contact email
- `robots.txt` on business websites (a missing file is treated as allowed; a file we cannot read means that site is skipped)

Common Crawl's index sometimes times out on a broad prefix. The discover step
retries once, then tries a single A–Z / 0–9 split for one prefix, and gives up
on that crawl if errors continue. It does not keep pounding the index.

## Tests

```powershell
pytest
```

Fixtures in `tests/fixtures/` cover a trimmed booking JSON bundle (the field
names observed on a live MoeGo booking page), the HTML shell, and an embed page.

## Outreach and MoeGo's terms

This repository does not send email. If you email these businesses, CAN-SPAM
applies to commercial messages:

- identify yourself with a real name and a real sending address
- use a subject line that reflects the message
- include your physical postal address
- tell recipients they can opt out, and honor opt-out requests promptly
- honor the do-not-contact flag in this database, including people who ask you to stop

Read MoeGo's Terms of Service and the booking site's `robots.txt` before a large
crawl. Use this tool to read public booking pages the way a visitor does. Do
not use it to access accounts, private APIs, or customer data. You are
responsible for how you contact the businesses you find.
