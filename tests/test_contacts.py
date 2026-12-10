from moego_leads.extract.contacts import (
    extract_emails,
    extract_phones,
    normalize_phone,
    prefer_generic_email,
)


def test_phone_normalization_and_extraction():
    assert normalize_phone("6165233398") == "(616) 523-3398"
    assert normalize_phone("941-840-2936") == "(941) 840-2936"
    assert normalize_phone("+1 (941) 555-0136") == "(941) 555-0136"
    assert normalize_phone("123") is None
    assert normalize_phone("000-000-0000") is None
    phones = extract_phones("Text 941-840-2936 or call (616) 523-3398. Price is $15.")
    assert phones == ["(941) 840-2936", "(616) 523-3398"]


def test_email_preference_and_rejection():
    text = "Email hello@sitpretty.example or jane@sitpretty.example. Skip sentry@sentry.io."
    emails = extract_emails(text)
    assert emails == ["hello@sitpretty.example", "jane@sitpretty.example"]
    assert prefer_generic_email(emails) == "hello@sitpretty.example"
    assert extract_emails("owner@secret.example") == ["owner@secret.example"]
    assert extract_emails("see file@cdn.example.png") == []
    assert extract_emails("noreply@shop.example") == []
