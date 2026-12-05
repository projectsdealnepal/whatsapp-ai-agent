"""Unit tests: webhook security, parsing, scheduling, booking rules, FAQ and HubSpot calls."""

import hashlib
import hmac
import json
from datetime import date, datetime

import httpx

from conftest import PRIYA, webhook
from wa_agent.crm import HubSpotCRM
from wa_agent.whatsapp import CloudAPISender, parse_webhook, verify_signature


# webhook security -----------------------------------------------------------

def test_webhook_verification(make_env):
    _, http, *_ = make_env()
    ok = http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    bad = http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_signature_checked_when_app_secret_set(make_env):
    _, http, sender, _ = make_env(whatsapp_app_secret="topsecret")
    body = json.dumps(webhook(PRIYA, "Hi", "wamid.1")).encode()
    assert http.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=deadbeef"}).status_code == 401
    good = "sha256=" + hmac.new(b"topsecret", body, hashlib.sha256).hexdigest()
    assert http.post("/webhook", content=body, headers={"X-Hub-Signature-256": good}).status_code == 200
    assert len(sender.outbox) == 1


def test_verify_signature_rejects_missing_header():
    assert not verify_signature("s", b"{}", None)
    assert verify_signature("", b"{}", None)  # dev mode


def test_parse_ignores_statuses_and_describes_media():
    payload = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "44", "profile": {"name": "Ann"}}],
        "statuses": [{"id": "x", "status": "read"}],
        "messages": [
            {"from": "44", "id": "a", "type": "image", "image": {"caption": "the damp patch"}},
            {"from": "44", "id": "b", "type": "interactive", "interactive": {"button_reply": {"title": "Book a viewing"}}},
            {"from": "44", "id": "c", "type": "audio", "audio": {}},
        ],
    }}]}]}
    msgs = parse_webhook(payload)
    assert [m.text for m in msgs] == ["[sent a photo] the damp patch", "Book a viewing", "[sent a voice note]"]
    assert msgs[0].profile_name == "Ann"
    assert parse_webhook({"entry": [{"changes": [{"value": {"statuses": [{}]}}]}]}) == []


def test_cloud_api_sender_payload():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    sender = CloudAPISender("tok", "999", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert sender.send_text("447700900123", "Hello") == "wamid.out"
    assert seen["url"].endswith("/v21.0/999/messages")
    assert seen["body"]["to"] == "447700900123" and seen["body"]["text"]["body"] == "Hello"


# scheduling and booking -----------------------------------------------------

def test_slots_respect_hours_notice_and_closed_days(make_env):
    svc, *_ = make_env()
    s = svc.scheduler
    assert s.slots_on(date(2026, 12, 6)) == []  # Sunday: closed
    today = s.slots_on(date(2026, 12, 5))  # it's 10:00 Saturday; 2 hours' notice
    assert today[0] == datetime(2026, 12, 5, 12, 0)
    assert today[-1] == datetime(2026, 12, 5, 16, 30)
    assert s.slots_on(date(2027, 3, 1)) == []  # beyond the booking window


def test_booking_rules(make_env):
    svc, *_ = make_env()
    tools = svc.tools
    svc.store.upsert_contact("1", "A", inbound=True)
    svc.store.upsert_contact("2", "B", inbound=True)

    no_name = tools.run("1", "book_viewing", {"listing_id": "HL-101", "start": "2026-12-08T14:00"})
    assert not no_name["booked"] and "name" in no_name["error"]

    tools.run("1", "save_lead", {"name": "Ann Lee"})
    tools.run("2", "save_lead", {"name": "Bob Kay"})
    assert tools.run("1", "book_viewing", {"listing_id": "HL-101", "start": "2026-12-08T14:00"})["booked"]

    taken = tools.run("2", "book_viewing", {"listing_id": "HL-202", "start": "2026-12-08T14:00"})
    assert not taken["booked"] and taken["alternatives"]
    assert "14:00" not in [a["start"][-5:] for a in taken["alternatives"]]

    assert not tools.run("2", "book_viewing", {"listing_id": "HL-101", "start": "2026-12-06T11:00"})["booked"]  # Sunday
    assert not tools.run("2", "book_viewing", {"listing_id": "NOPE", "start": "2026-12-08T15:00"})["booked"]
    assert tools.run("2", "nonexistent_tool", {})["error"]


def test_lead_becomes_qualified_when_required_fields_known(make_env):
    svc, *_ = make_env()
    svc.store.upsert_contact("1", "A", inbound=True)
    r = svc.tools.run("1", "save_lead", {"bedrooms": 2, "area": "Ancoats"})
    assert r["status"] == "qualifying" and set(r["still_needed"]) == {"name", "max_rent", "move_in"}
    r = svc.tools.run("1", "save_lead", {"name": "Ann Lee", "max_rent": 1300, "move_in": "2027-01-10"})
    assert r["status"] == "qualified" and r["still_needed"] == []


def test_faq_and_listing_search(make_env):
    svc, *_ = make_env()
    assert "5 weeks" in svc.business.search_faq("how much is the deposit")[0]["a"]
    assert svc.tools.run("x", "search_faq", {"question": "zzz qqq"})["found"] is False
    pets = svc.business.search_listings(pets=True, max_rent=1300)
    assert [p["id"] for p in pets] == ["HL-202"]


def test_crm_outage_does_not_break_the_chat(make_env):
    svc, *_ = make_env()

    def down(*a, **k):
        raise ConnectionError("HubSpot down")

    svc.crm.upsert_contact = down
    svc.store.upsert_contact("1", "A", inbound=True)
    assert svc.tools.run("1", "save_lead", {"name": "Ann"})["saved"]["name"] == "Ann"
    assert any(e["kind"] == "crm_error" for e in svc.store.events("1"))


# HubSpot --------------------------------------------------------------------

def test_hubspot_creates_contact_then_updates_and_notes():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"results": []})
        if request.method == "POST" and request.url.path == "/crm/v3/objects/contacts":
            return httpx.Response(201, json={"id": "901"})
        return httpx.Response(200, json={"id": "901"})

    crm = HubSpotCRM("t", client=httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(handler)))
    cid = crm.upsert_contact("447700900123", {"name": "Priya Shah"}, "qualified", None)
    assert cid == "901"
    method, path, body = calls[1]
    assert (method, path) == ("POST", "/crm/v3/objects/contacts")
    assert body["properties"] == {"phone": "+447700900123", "lifecyclestage": "lead", "hs_lead_status": "IN_PROGRESS", "firstname": "Priya", "lastname": "Shah"}

    crm.upsert_contact("447700900123", {"name": "Priya Shah"}, "booked", "901")
    assert calls[-1][:2] == ("PATCH", "/crm/v3/objects/contacts/901")
    assert "lifecyclestage" not in calls[-1][2]["properties"]

    crm.add_note("901", "Viewing booked")
    note = calls[-1][2]
    assert note["associations"][0]["to"]["id"] == "901"
    assert note["properties"]["hs_note_body"] == "Viewing booked"


def test_availability_lists_the_whole_day(make_env):
    svc, *_ = make_env()
    svc.store.upsert_contact("1", "A", inbound=True)
    r = svc.tools.run("1", "check_availability", {"date": "2026-12-08"})
    assert r["free_times"][0] == "10:00" and r["free_times"][-1] == "16:30"
    assert "14:00" in r["free_times"]  # afternoon slots are no longer cut off


def test_flag_for_team_keeps_the_ai_in_the_chat(make_env):
    svc, *_ = make_env()
    svc.store.upsert_contact("1", "A", inbound=True)
    assert svc.tools.run("1", "flag_for_team", {"question": "Offer £1,200 on HL-101"})["flagged"]
    c = svc.store.contact("1")
    assert c["mode"] == "bot" and c["needs_attention"] and "1,200" in c["handoff_reason"]
