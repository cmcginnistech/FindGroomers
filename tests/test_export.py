from moego_leads.export.writers import include_in_export
from moego_leads.models import Business
from moego_leads.polite import RateLimiter, RobotsCache, redact_url

import httpx


def test_do_not_contact_is_left_out_of_exports():
    flagged = Business(slug_key="a", slug="A", business_name="A", do_not_contact=True, outreach_status="new")
    by_status = Business(
        slug_key="b",
        slug="B",
        business_name="B",
        do_not_contact=False,
        outreach_status="do_not_contact",
    )
    ok = Business(slug_key="c", slug="C", business_name="C", outreach_status="contacted")
    assert include_in_export(flagged) is False
    assert include_in_export(by_status) is False
    assert include_in_export(ok) is True


def test_urls_logged_with_search_keys_are_redacted():
    url = "https://serpapi.com/search.json?engine=google&q=dogs&api_key=super-secret"
    redacted = redact_url(url)
    assert "super-secret" not in redacted
    assert "q=dogs" in redacted


def test_robots_txt_is_honored():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            body = "User-agent: *\nDisallow: /contact\nAllow: /\n"
            return httpx.Response(200, text=body)
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cache = RobotsCache(client, RateLimiter(0, 0, 3, 0), "MoeGoLeads/0.1", enabled=True)
    assert cache.allowed("https://shop.example/") is True
    assert cache.allowed("https://shop.example/contact") is False


def test_missing_robots_txt_allows_the_page():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cache = RobotsCache(client, RateLimiter(0, 0, 3, 0), "MoeGoLeads/0.1", enabled=True)
    assert cache.allowed("https://shop.example/about") is True
