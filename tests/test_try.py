"""Option A (try pages) and Option B (number routing)."""

from fastapi.testclient import TestClient

from conftest import webhook
from wa_agent.app import _visitor_wa_id, create_app
from wa_agent.business import Business
from wa_agent.config import ROOT


def infinity_script(wa):
    return {wa: [
        {"content": [{"type": "tool_use", "name": "search_services", "input": {"query": "dental implant"}}]},
        {"content": [{"type": "text", "text": "A single Straumann implant (including abutment and crown) is from *£2,875*, or £67 a month. Would you like a consultation?"}]},
        {"content": [
            {"type": "tool_use", "name": "save_lead", "input": {"name": "Sarah Jones", "interest": "dental implant", "location": "Leeds (97 Armley Ridge Road, LS12 3PE)"}},
            {"type": "tool_use", "name": "book_appointment", "input": {"service_id": "consult-extensive", "start": "2026-12-08T10:00", "location": "Leeds (97 Armley Ridge Road, LS12 3PE)"}},
        ]},
        {"content": [{"type": "text", "text": "Booked ✅ *Tue 8 Dec, 10am* in Leeds."}]},
    ]}


def make_try(make_env, script=None, **kw):
    svc, http, sender, crm = make_env(script=script or {}, enable_try=True, dashboard_password="pw", **kw)
    http.auth = ("staff", "pw")
    return svc, http


def test_try_page_runs_a_private_chat_for_a_real_profile(make_env):
    token = "a" * 32
    wa = _visitor_wa_id("infinity-dental", token)
    svc, http = make_try(make_env, script=infinity_script(wa))
    http.cookies.set("try_visitor", token)

    assert http.get("/try/infinity-dental").status_code == 200
    info = http.get("/api/try/infinity-dental/info").json()
    assert info["name"] == "Infinity Dental Clinic" and info["kind"] == "services"
    assert info["examples"] and "website" in info["demo_note"]

    d = http.post("/api/try/infinity-dental/send", json={"text": "How much is an implant?"}).json()
    assert "£2,875" in d["messages"][-1]["text"]
    d = http.post("/api/try/infinity-dental/send", json={"text": "Book me in, Sarah Jones, Leeds"}).json()
    assert d["contact"]["lead_status"] == "booked"
    assert d["bookings"][0]["listing_title"].startswith("Extensive consultation")
    assert d["used"] == 2

    # another visitor sees an empty chat, and the main dashboard never sees try chats
    http.cookies.set("try_visitor", "b" * 32)
    assert http.get("/api/try/infinity-dental/state").json()["messages"] == []
    assert http.get("/api/conversations").json() == []
    assert len(http.get("/api/conversations?b=infinity-dental").json()) == 1


def test_try_limits_and_unknown_business(make_env):
    svc, http = make_try(make_env, try_msgs_per_visitor=2)
    assert http.get("/try/nope").status_code == 404
    assert http.get("/try/../data").status_code == 404
    for _ in range(2):
        assert http.post("/api/try/dr-hass-clinic/send", json={"text": "hi"}).status_code == 200
    r = http.post("/api/try/dr-hass-clinic/send", json={"text": "hi"})
    assert r.status_code == 429 and "Start again" in r.json()["detail"]
    http.post("/api/try/dr-hass-clinic/reset")
    assert http.post("/api/try/dr-hass-clinic/send", json={"text": "hi"}).status_code == 200


def test_try_pages_off_by_default(make_env):
    svc, http, *_ = make_env()
    assert http.get("/try/infinity-dental").status_code == 404


def test_public_demo_keeps_staff_pages_locked(make_env):
    svc, http, *_ = make_env(enable_try=True)
    assert http.get("/api/conversations").status_code == 503
    svc, http = make_try(make_env)
    http.auth = None
    assert http.get("/api/conversations").status_code == 401
    assert http.get("/api/try/dermaesthetica/info").status_code == 200


def test_staff_can_take_over_a_try_chat(make_env):
    svc, http = make_try(make_env)
    http.post("/api/try/dermaesthetica/send", json={"text": "hello"})
    assert http.post("/api/try/dermaesthetica/takeover").json()["contact"]["mode"] == "human"
    d = http.post("/api/try/dermaesthetica/staff", json={"text": "Hi, it's the clinic team"}).json()
    assert d["messages"][-1]["author"] == "staff"


def test_number_routing_sends_a_tester_to_their_business(make_env):
    svc, http, sender, _ = make_env(script={})
    assert http.post("/api/routes", json={"phone": "+44 7700 900111", "business": "dr-hass-clinic"}).status_code == 200
    assert http.post("/api/routes", json={"phone": "447700900222", "business": "nope"}).status_code == 404
    http.post("/webhook", json=webhook("447700900111", "How much is lip filler?", "wamid.r1"))
    reg = http.app.state.registry
    assert reg.get("dr-hass-clinic").store.contact("447700900111") is not None
    assert svc.store.contact("447700900111") is None  # not the main business
    assert http.get("/api/routes").json()["routes"] == {"447700900111": "dr-hass-clinic"}


def test_business_profiles_are_valid():
    for path in (ROOT / "businesses").glob("*.json"):
        b = Business.load(path)
        assert b.name and b.hours and b.required_fields[0] == "name"
        if b.kind == "services":
            ids = [s["id"] for s in b.services]
            assert len(ids) == len(set(ids)), path.name
            assert all(s.get("price") for s in b.services), path.name
            assert b.examples and b.data.get("demo_note") and b.data.get("source", {}).get("website")


def test_service_search_finds_by_alias():
    b = Business.load(ROOT / "businesses" / "dr-hass-clinic.json")
    assert b.search_services("botox")[0]["id"].startswith("aw-")
    assert b.search_services("lips")[0]["id"] == "lips"
    assert b.search_services("unicorn horn") == []


def test_property_profiles_search_by_deal_budget_and_bedrooms():
    from wa_agent.tools import build_specs
    pc = Business.load(ROOT / "businesses" / "property-concierge.json")
    assert pc.deals == ["rent", "sale"] and pc.rent_period == "year"
    rent = pc.search_listings(deal="rent", max_rent=110000)
    assert [x["id"] for x in rent] == ["PC-986", "PC-814"]
    assert all(x["deal"] == "sale" for x in pc.search_listings(deal="sale"))
    spec = next(t for t in build_specs(pc) if t["name"] == "search_listings")
    assert "per year" in spec["input_schema"]["properties"]["max_rent"]["description"]
    assert spec["input_schema"]["properties"]["deal"]["enum"] == ["rent", "sale"]

    ar = Business.load(ROOT / "businesses" / "al-ruwad.json")
    assert {x["id"] for x in ar.search_listings(bedrooms=3, max_rent=4000000)} == {"AR-3", "AR-4", "AR-5", "AR-6", "AR-7"}

    # the original lettings demo keeps its monthly wording
    hl = Business.load(ROOT / "businesses" / "harbourside-lettings.json")
    spec = next(t for t in build_specs(hl) if t["name"] == "search_listings")
    assert "deal" not in spec["input_schema"]["properties"]


def test_every_profile_builds_tools():
    from wa_agent.tools import build_specs
    for path in (ROOT / "businesses").glob("*.json"):
        names = [t["name"] for t in build_specs(Business.load(path))]
        assert "save_lead" in names and "handoff_to_human" in names, path.name
