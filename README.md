---
title: WhatsApp AI agent demo
sdk: docker
app_port: 7860
---

# WhatsApp AI sales & support agent

Leads who message a business on WhatsApp often wait hours for a reply, and by then many have gone elsewhere. This agent replies in seconds, day or night:

- **Answers questions** from the business's own listings and FAQ. It never makes up a price or a policy.
- **Qualifies the lead** by asking for budget, area, move-in date and name, one question at a time.
- **Books a viewing** in a real free slot. Two people can't get the same slot.
- **Logs every lead to HubSpot**, or keeps leads in its own database if there's no HubSpot account.
- **Hands the chat to a person** for complaints, repairs, deposits, legal questions, or when the customer asks. The AI then stays quiet.
- **Staff dashboard:** see every chat, what the AI did and why, and take over any conversation.

The demo business is *Harbourside Lettings*, a made-up letting agency in Manchester. Swap in your own business by editing one JSON file.

**▶ Demo video (86 s):** [`docs/whatsapp-agent-demo.mp4`](docs/whatsapp-agent-demo.mp4)

| Customer's phone | Staff dashboard |
|---|---|
| ![Phone](docs/phone.png) | ![Dashboard](docs/dashboard.png) |

When a chat needs a person, it jumps to the top of the inbox marked **Needs you**:

![Handoff](docs/handoff.png)

## How it works

```
WhatsApp ──► Meta Cloud API ──► POST /webhook  (signature checked, duplicates dropped)
                                     │
                                     ▼
                         staff own this chat? ── yes ──► notify dashboard, AI stays quiet
                                     │ no
                                     ▼
                Claude (tool use) ◄──► tools: search_listings · search_faq · save_lead
                                     │        check_availability · book_viewing · handoff_to_human
                                     ▼
                 reply sent on WhatsApp · SQLite (chats, leads, bookings, audit log) · HubSpot
```

- `wa_agent/agent.py`: the prompt and the model's tool loop (Claude or Gemini; `wa_agent/llm.py` adapts Gemini to the same interface). The AI only states facts that come back from a tool.
- `wa_agent/tools.py`: the six tools and the rules behind them. A booking needs the customer's name and a free slot, and a CRM outage never breaks the chat.
- `wa_agent/whatsapp.py`: webhook parsing (text, buttons, photos, voice notes), Meta signature check, and sending.
- `wa_agent/crm.py`: HubSpot contact upsert (matched by phone), lead status, and notes.
- `wa_agent/scheduling.py`: viewing hours, 2 hours' notice, booking window.
- `wa_agent/service.py`: per-chat locking, handoff, staff replies, WhatsApp's 24-hour rule.
- `wa_agent/static/`: staff dashboard and the phone simulator.
- `data/business.json`: everything about the business (FAQ, listings, hours, what counts as a qualified lead, when to hand off).

## Run it in 1 minute (no keys needed)

```bash
pip install -e ".[dev]"
SCRIPT_FILE=data/demo_script.json FIXED_NOW=2026-12-05T21:42 ENABLE_SIMULATOR=1 python -m wa_agent
```

Open <http://localhost:8000/simulator> (the customer's phone) and <http://localhost:8000> (the staff dashboard). Send the messages from the demo:

1. `Hi! Saw your ad. Do you have any 2-bed flats in Ancoats under £1,400?`
2. `1st Feb ideally. It's me and my partner, both working full time. We have a cat`
3. `Yes please! Is Tuesday possible?`
4. `2pm is perfect. Priya Shah`

> **About demo mode:** with `SCRIPT_FILE`, Claude's replies are read from `data/demo_script.json`. Those replies were written by hand to show the flow without an API key. Everything else runs for real: the listing search, lead saving, slot checks, booking, CRM sync, handoff and dashboard. To talk to a real model, set `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` and leave `SCRIPT_FILE` empty.

## Run it with Gemini or Claude

The agent works with either model. Put `GEMINI_API_KEY` (free tier available at [Google AI Studio](https://aistudio.google.com/apikey)) or `ANTHROPIC_API_KEY` in `.env`. With both set, `LLM_PROVIDER` chooses (`auto` prefers Claude).

```bash
cp .env.example .env               # add GEMINI_API_KEY and/or ANTHROPIC_API_KEY
python scripts/scenarios.py        # 12 test conversations → runs/scenario-report.md
python scripts/chat.py             # chat with the agent in your terminal
python scripts/chat.py --record runs/my_test.json   # also save Claude's turns, to replay later
ENABLE_SIMULATOR=1 python -m wa_agent               # or use the phone simulator + dashboard
```

## Try pages for prospects (one per business)

Every profile in `businesses/` (clinics with real treatment menus and prices, or letting agencies) gets a public
page at `/try/<name>` when `ENABLE_TRY=1`. The visitor chats on a WhatsApp-style phone as a customer would and
sees, next to it, what the AI saved, what it booked and every step it took. They can take over the chat as staff.

![Try page](docs/try-page.png)

- Each visitor has a private chat; message limits per chat, per connection and per day cap the API cost.
- Staff pages are locked on a public demo until `DASHBOARD_PASSWORD` is set. Switch businesses in the dashboard
  or open `/?b=<name>`.
- Hosting on Vercel (with Postgres), Hugging Face Spaces or Render: [docs/HOSTING.md](docs/HOSTING.md).
- Real WhatsApp testing on Meta's test number, with each tester's phone routed to their own business:
  [docs/WHATSAPP_TEST_SETUP.md](docs/WHATSAPP_TEST_SETUP.md).

## Connect a real WhatsApp number

1. In [Meta for Developers](https://developers.facebook.com/), create an app, add **WhatsApp**, and copy the **access token** and **phone number ID** into `.env`. Copy **App secret** (App settings → Basic) into `WHATSAPP_APP_SECRET`.
2. Deploy the server somewhere with HTTPS (Docker image included), or use a tunnel such as `cloudflared` or `ngrok` while testing.
3. In WhatsApp → Configuration, set the callback URL to `https://your-host/webhook`, use your `WHATSAPP_VERIFY_TOKEN`, and subscribe to **messages**.
4. Set `DASHBOARD_PASSWORD` and keep `ENABLE_SIMULATOR` off in production.

```bash
docker build -t wa-agent . && docker run -p 8000:8000 --env-file .env -v wa_data:/data wa-agent
```

**HubSpot:** create a private app with `crm.objects.contacts.read/write` scopes and put its token in `HUBSPOT_TOKEN`. The agent finds contacts by phone number, creates them if needed, keeps `hs_lead_status` current, and adds a note when a lead is qualified or books a viewing.

**WhatsApp's 24-hour rule:** businesses may send free-form messages only within 24 hours of the customer's last message. The dashboard refuses a staff reply after that and says why. (Sending an approved template is the next step; it isn't built yet.)

## Tests

The suite also runs on Postgres: `TEST_DATABASE_URL=postgresql://... pytest`.


```bash
pytest -q     # 24 tests
```

The tests cover:
- full conversations through the real webhook, tools, database and CRM sync
- duplicate deliveries from Meta
- handoff and staff takeover
- the 24-hour rule
- the AI failing safely when Claude is down
- signature checks, parsing of photos, voice notes and buttons
- slot rules and double-booking
- HubSpot request shapes
- the dashboard password

## Status and limits

- The WhatsApp Cloud API and HubSpot calls follow their documented formats and are tested against mocked HTTP. They have **not yet been run against a live WhatsApp number or a live HubSpot account.**
- Bookings are stored in the agent's own calendar. Google Calendar or Cal.com would plug in where `scheduling.py` checks for free slots.
- Photos and voice notes are noted in the chat ("[sent a voice note]"), not transcribed.
- One business per deployment.

## Adapt it

Most businesses only need a new `data/business.json`. Clinics, salons, car dealers and course providers follow the same pattern: answer, qualify, book, hand off. The tools are plain Python functions, so adding one (check stock, take a deposit link, look up an order) takes a few lines.

---

Built by Anand · gachhadar.anand@gmail.com
