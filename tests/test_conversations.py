"""End-to-end conversations through the real webhook, tools, database and CRM sync.
Claude's turns are replayed from data/demo_script.json."""

from conftest import PRIYA, TOM, webhook

PRIYA_MESSAGES = [
    "Hi! Saw your ad. Do you have any 2-bed flats in Ancoats under £1,400?",
    "1st Feb ideally. It's me and my partner, both working full time. We have a cat",
    "Yes please! Is Tuesday possible?",
    "2pm is perfect. Priya Shah",
]


def run_priya(http):
    for i, text in enumerate(PRIYA_MESSAGES):
        r = http.post("/webhook", json=webhook(PRIYA, text, f"wamid.p{i}", "Priya"))
        assert r.status_code == 200


def test_sales_conversation_qualifies_books_and_logs_to_crm(make_env):
    svc, http, sender, crm = make_env()
    run_priya(http)

    replies = [body for to, body in sender.outbox if to == PRIYA]
    assert len(replies) == 4
    assert "Cotton Mill Lofts" in replies[0] and "Murrays' Yard" in replies[0]
    assert "Tue 8 Dec, 2pm" in replies[-1]

    contact = svc.store.contact(PRIYA)
    assert contact["lead_status"] == "booked"
    assert contact["lead"]["name"] == "Priya Shah"
    assert contact["lead"]["move_in"] == "2027-02-01"
    assert contact["mode"] == "bot"

    bookings = svc.store.bookings(PRIYA)
    assert [(b["listing_id"], b["start_at"]) for b in bookings] == [("HL-101", "2026-12-08T14:00")]

    # CRM: one contact, kept up to date; notes when qualified-or-booked
    assert len(crm.contacts) == 1
    (cid, record), = crm.contacts.items()
    assert record["status"] == "booked" and contact["crm_id"] == cid
    assert any("Viewing booked: Cotton Mill Lofts" in text for _, text in crm.notes)


def test_tool_results_are_what_the_model_sees(make_env):
    svc, http, *_ = make_env()
    http.post("/webhook", json=webhook(PRIYA, PRIYA_MESSAGES[0], "wamid.1"))
    search = next(e for e in svc.store.events(PRIYA) if e["kind"] == "tool:search_listings")
    ids = [x["id"] for x in search["detail"]["result"]["listings"]]
    assert ids == ["HL-101", "HL-102"]  # both Ancoats 2-beds under £1,400, cheapest first


def test_duplicate_webhook_is_answered_once(make_env):
    svc, http, sender, _ = make_env()
    payload = webhook(PRIYA, PRIYA_MESSAGES[0], "wamid.same")
    http.post("/webhook", json=payload)
    http.post("/webhook", json=payload)  # Meta retries deliveries
    assert len(sender.outbox) == 1
    assert len(svc.store.messages(PRIYA)) == 2


def test_handoff_stops_the_bot_until_released(make_env):
    svc, http, sender, _ = make_env()
    http.post("/webhook", json=webhook(TOM, "Boiler broken again, no hot water!", "wamid.t1", "Tom Reid"))
    contact = svc.store.contact(TOM)
    assert contact["mode"] == "human" and contact["needs_attention"]
    assert "repair" in contact["handoff_reason"]
    assert len(sender.outbox) == 1  # the apology

    http.post("/webhook", json=webhook(TOM, "Hello??", "wamid.t2", "Tom Reid"))
    assert len(sender.outbox) == 1  # the AI stays quiet while staff own the chat

    r = http.post(f"/api/conversations/{TOM}/reply", json={"text": "Hi Tom, an engineer is booked for 2-4pm today."})
    assert r.status_code == 200
    assert sender.outbox[-1] == (TOM, "Hi Tom, an engineer is booked for 2-4pm today.")
    assert svc.store.messages(TOM)[-1]["author"] == "staff"
    assert not svc.store.contact(TOM)["needs_attention"]

    assert http.post(f"/api/conversations/{TOM}/release").json() == {"mode": "bot"}
    assert svc.store.contact(TOM)["mode"] == "bot"


def test_staff_can_take_over_any_chat(make_env):
    svc, http, sender, _ = make_env()
    http.post("/webhook", json=webhook(PRIYA, PRIYA_MESSAGES[0], "wamid.1"))
    http.post(f"/api/conversations/{PRIYA}/takeover")
    http.post("/webhook", json=webhook(PRIYA, PRIYA_MESSAGES[1], "wamid.2"))
    assert len(sender.outbox) == 1


def test_staff_reply_blocked_after_24_hours(make_env, clock):
    svc, http, *_ = make_env()
    http.post("/webhook", json=webhook(TOM, "No hot water", "wamid.t1"))
    clock.advance(hours=25)
    r = http.post(f"/api/conversations/{TOM}/reply", json={"text": "Sorry for the delay"})
    assert r.status_code == 409
    assert "template" in r.json()["detail"]


def test_agent_failure_apologises_and_hands_off(make_env):
    svc, http, sender, _ = make_env()

    def boom(**_):
        raise RuntimeError("API down")

    svc.client.messages.create = boom
    http.post("/webhook", json=webhook(PRIYA, "Hi", "wamid.x"))
    assert "trouble" in sender.outbox[-1][1]
    assert svc.store.contact(PRIYA)["mode"] == "human"


def test_dashboard_api_lists_conversations_and_bookings(make_env):
    svc, http, *_ = make_env()
    run_priya(http)
    http.post("/webhook", json=webhook(TOM, "No hot water", "wamid.t1", "Tom Reid"))
    convs = http.get("/api/conversations").json()
    assert convs[0]["wa_id"] == TOM  # chats that need a person come first
    detail = http.get(f"/api/conversations/{PRIYA}").json()
    assert detail["bookings"][0]["label"] == "Tue 8 Dec, 2 pm"
    assert any(a["kind"] == "tool:book_viewing" for a in detail["activity"])
    assert http.get("/api/conversations/000").status_code == 404


def test_dashboard_password(make_env):
    _, http, *_ = make_env(dashboard_password="s3cret")
    assert http.get("/api/conversations").status_code == 401
    assert http.get("/api/conversations", auth=("staff", "wrong")).status_code == 401
    assert http.get("/api/conversations", auth=("staff", "s3cret")).status_code == 200


def test_history_marks_staff_turns(make_env):
    svc, http, *_ = make_env()
    http.post("/webhook", json=webhook(TOM, "No hot water", "wamid.t1"))
    http.post(f"/api/conversations/{TOM}/reply", json={"text": "Engineer booked"})
    http.post("/webhook", json=webhook(TOM, "Thanks", "wamid.t2"))
    turns = svc.agent.history(TOM)
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert "[Staff member replied] Engineer booked" in turns[1]["content"]
