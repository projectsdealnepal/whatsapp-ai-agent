"""The agent: builds the prompt, runs Claude's tool loop, returns the WhatsApp reply."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from .business import Business
from .llm import block_to_dict
from .scheduling import fmt_slot
from .store import Store
from .tools import ToolBox

MAX_STEPS = 8
HISTORY = 30

SYSTEM = """You are the WhatsApp assistant for {name}. {description}
Today is {today}. Times are local ({timezone}).

How you write
- This is WhatsApp: short, friendly messages (under 80 words), plain text, no headings or tables.
  Use *bold* only for a {item_noun} name or a booked time. Reply in the customer's language.
- Ask at most one question per message.

What you do
1. Answer questions using your tools only. Never invent a {item_noun}, price, date, fee or policy,
   and never say what the business will or won't accept. If your tools don't have the answer, or the
   customer makes an offer or special request, use flag_for_team, tell them you've asked the team,
   and carry on helping.
2. Qualify {customer_noun}: you need {required}. Also useful: {nice}.
   Call save_lead every time the customer tells you one of these.
3. {sell_step}
4. Hand off with handoff_to_human only for: {handoff}. After a handoff, say sorry if they are
   unhappy, tell them a person will reply here, and stop selling.
{rules}
What we know about this customer
- WhatsApp name: {profile_name}
- Lead details saved so far: {lead}
- Lead status: {lead_status}
- Booked {booking_noun}s: {bookings}
"""

SELL_LETTINGS = ("Offer matching properties (search_listings) and then a viewing: check_availability, let the\n"
                 "   customer choose, confirm their full name, then book_viewing. Repeat the booked time back.")
SELL_SERVICES = ("Find the right {item_noun} with search_services. When they're interested, offer a {booking_noun}:\n"
                 "   check_availability, let them choose a time{where}, confirm their full name, then book_appointment.\n"
                 "   Repeat the booked time back.")


@dataclass
class AgentReply:
    text: str
    tool_calls: list[dict]
    handed_off: bool


class Agent:
    def __init__(self, client, model: str, business: Business, store: Store, tools: ToolBox, clock):
        self.client = client
        self.model = model
        self.business = business
        self.store = store
        self.tools = tools
        self.clock = clock

    def system_prompt(self, wa_id: str) -> str:
        c = self.store.contact(wa_id) or {}
        biz = self.business
        bookings = [
            f"{biz.item_title(b['listing_id'])} at {fmt_slot(datetime.fromisoformat(b['start_at']))}"
            for b in self.store.bookings(wa_id)
            if b["status"] == "confirmed"
        ]
        if biz.kind == "lettings":
            sell = SELL_LETTINGS
        else:
            where = " and location (" + ", ".join(biz.locations) + ")" if len(biz.locations) > 1 else ""
            sell = SELL_SERVICES.format(item_noun=biz.item_noun, booking_noun=biz.booking_noun, where=where)
        rules = "".join(f"- {r}\n" for r in biz.rules)
        if rules:
            rules = "\nRules for this business\n" + rules
        now = self.clock()
        return SYSTEM.format(
            name=self.business.name,
            description=self.business.data.get("description", ""),
            today=now.strftime("%A %d %B %Y, %H:%M"),
            timezone=self.business.data.get("timezone", "local"),
            required=", ".join(biz.required_fields),
            nice=", ".join(f["name"] for f in biz.lead_fields if not f.get("required")) or "nothing else",
            item_noun=biz.item_noun,
            customer_noun=biz.customer_noun,
            booking_noun=biz.booking_noun,
            sell_step=sell,
            rules=rules,
            handoff="; ".join(self.business.data.get("handoff_topics", [])),
            profile_name=c.get("profile_name") or "unknown",
            lead=json.dumps(c.get("lead", {})),
            lead_status=c.get("lead_status", "new"),
            bookings="; ".join(bookings) or "none",
        )

    def history(self, wa_id: str) -> list[dict]:
        """Stored chat as alternating user/assistant turns. Staff replies count as our side."""
        turns: list[dict] = []
        for m in self.store.messages(wa_id, limit=HISTORY):
            role = "user" if m["direction"] == "in" else "assistant"
            text = m["text"] if m["author"] != "staff" else f"[Staff member replied] {m['text']}"
            if turns and turns[-1]["role"] == role:
                turns[-1]["content"] += "\n" + text
            else:
                turns.append({"role": role, "content": text})
        while turns and turns[0]["role"] != "user":
            turns.pop(0)
        return turns

    def reply(self, wa_id: str) -> AgentReply:
        if hasattr(self.client, "begin"):
            self.client.begin(wa_id)
        messages = self.history(wa_id)
        calls: list[dict] = []
        handed_off = False
        texts: list[str] = []
        for _ in range(MAX_STEPS):
            response = self.client.messages.create(
                model=self.model,
                max_tokens=600,
                system=self.system_prompt(wa_id),
                tools=self.tools.specs,
                messages=messages,
            )
            content = [block_to_dict(b) for b in response.content]
            texts = [b["text"] for b in content if b["type"] == "text" and b["text"].strip()]
            uses = [b for b in content if b["type"] == "tool_use"]
            if response.stop_reason != "tool_use" or not uses:
                break
            messages.append({"role": "assistant", "content": content})
            results = []
            for use in uses:
                result = self.tools.run(wa_id, use["name"], use["input"])
                calls.append({"name": use["name"], "input": use["input"], "result": result})
                handed_off = handed_off or use["name"] == "handoff_to_human"
                results.append({"type": "tool_result", "tool_use_id": use["id"], "content": json.dumps(result)})
            messages.append({"role": "user", "content": results})
        text = "\n\n".join(texts).strip()
        if not text:
            text = "Thanks for your message. A member of the team will get back to you shortly."
        return AgentReply(text=text, tool_calls=calls, handed_off=handed_off)
