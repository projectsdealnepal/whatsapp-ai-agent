"""Tools the agent can call. Each returns a JSON-serialisable dict that goes back to Claude."""

from __future__ import annotations

from datetime import date, datetime

from .business import Business
from .crm import CRM, lead_note
from .scheduling import Scheduler, fmt_slot
from .store import Store

TOOL_SPECS = [
    {
        "name": "search_listings",
        "description": "Search available properties. Use before mentioning any property, price or availability. All filters are optional.",
        "input_schema": {
            "type": "object",
            "properties": {
                "area": {"type": "string", "description": "Neighbourhood, e.g. Ancoats"},
                "max_rent": {"type": "number", "description": "Maximum monthly rent"},
                "bedrooms": {"type": "integer"},
                "pets": {"type": "boolean", "description": "Only pet-friendly listings"},
            },
        },
    },
    {
        "name": "search_faq",
        "description": "Look up the agency's policies (deposits, pets, documents, bills, tenancy length, office hours). Use before answering any policy question.",
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        },
    },
    {
        "name": "save_lead",
        "description": "Save what the customer has told you about themselves and what they need. Call it whenever you learn a new detail. Only pass fields the customer actually said.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Full name"},
                "email": {"type": "string"},
                "bedrooms": {"type": "integer"},
                "max_rent": {"type": "number", "description": "Monthly budget"},
                "area": {"type": "string"},
                "move_in": {"type": "string", "description": "Move-in date, YYYY-MM-DD"},
                "occupants": {"type": "string", "description": "Who will live there"},
                "employment": {"type": "string"},
                "pets": {"type": "string"},
                "interested_in": {"type": "string", "description": "Listing id(s) they like"},
                "notes": {"type": "string"},
            },
        },
    },
    {
        "name": "check_availability",
        "description": "Get free viewing slots. Pass a date (YYYY-MM-DD) to see that day, or nothing for the next few free slots.",
        "input_schema": {
            "type": "object",
            "properties": {"date": {"type": "string"}},
        },
    },
    {
        "name": "book_viewing",
        "description": "Book a viewing. Only after the customer has chosen a listing and a free slot and you know their name.",
        "input_schema": {
            "type": "object",
            "properties": {
                "listing_id": {"type": "string"},
                "start": {"type": "string", "description": "Slot start, YYYY-MM-DDTHH:MM, local time"},
            },
            "required": ["listing_id", "start"],
        },
    },
    {
        "name": "flag_for_team",
        "description": "Ask the team something you can't answer from your tools (a detail you can't find, a price offer, a special request) WITHOUT stopping the chat. Tell the customer you've asked and will come back to them, then keep helping.",
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "What the team needs to answer or decide"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "handoff_to_human",
        "description": "Pass the whole chat to a staff member and stop replying. Use only for the hand-off topics in your instructions (complaints, problems with past service, money disputes, medical or legal questions) or when the customer asks for a person.",
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "Short label, e.g. 'repair complaint'"},
                "summary": {"type": "string", "description": "2-3 sentences for the staff member"},
            },
            "required": ["reason", "summary"],
        },
    },
]


def _spec(name):
    return next(t for t in TOOL_SPECS if t["name"] == name)


def build_specs(business: Business) -> list[dict]:
    """The tools this business's agent gets, worded for what it sells."""
    noun, item = business.booking_noun, business.item_noun
    props = {"name": {"type": "string", "description": "Full name"},
             "email": {"type": "string"}, "phone": {"type": "string"}}
    for f in business.lead_fields:
        props[f["name"]] = {"type": f.get("type", "string"), "description": f.get("description", f["name"])}
    if business.locations:
        props.setdefault("location", {"type": "string", "description": "Preferred location: " + ", ".join(business.locations)})
    props["interested_in"] = {"type": "string", "description": f"Id(s) of the {item}s they like"}
    props["notes"] = {"type": "string"}
    save_lead = {
        "name": "save_lead",
        "description": "Save what the customer has told you about themselves and what they need. Call it whenever "
                       "you learn a new detail. Only pass what the customer actually said.",
        "input_schema": {"type": "object", "properties": props},
    }
    availability = {**_spec("check_availability"),
                    "description": f"Get free {noun} times. Pass a date (YYYY-MM-DD) to see that day, or nothing for the next free times."}
    faq = {**_spec("search_faq"),
           "description": "Look up the business's policies and practical details (prices policy, deposits, aftercare, "
                          "parking, opening hours, payment). Use before answering any such question."}
    common_tail = [_spec("flag_for_team"), _spec("handoff_to_human")]
    if business.kind == "lettings":
        search = _spec("search_listings")
        if business.deals != ["rent"] or business.rent_period != "month":
            props_l = dict(search["input_schema"]["properties"])
            budget = {"rent": f"rent per {business.rent_period}", "sale": "purchase price"}
            props_l["max_rent"] = {"type": "number", "description": "Maximum budget: " + " or ".join(budget[d] for d in business.deals)}
            if len(business.deals) > 1:
                props_l["deal"] = {"type": "string", "enum": business.deals, "description": "Renting or buying"}
            search = {**search, "input_schema": {"type": "object", "properties": props_l}}
        return [search, faq, save_lead, availability, _spec("book_viewing")] + common_tail
    search = {
        "name": "search_services",
        "description": f"Search the {item} menu: names, prices, durations and descriptions. Use before mentioning any "
                       f"{item} or price. All filters are optional; pass the customer's words as query.",
        "input_schema": {"type": "object", "properties": {
            "query": {"type": "string"},
            "category": {"type": "string", "description": "One of: " + ", ".join(business.categories())},
            "max_price": {"type": "number"},
        }},
    }
    book_props = {
        "service_id": {"type": "string", "description": f"Id of the {item}, or 'general' for a general {noun}"},
        "start": {"type": "string", "description": "Start, YYYY-MM-DDTHH:MM, local time"},
    }
    if business.locations:
        book_props["location"] = {"type": "string", "description": "One of: " + ", ".join(business.locations)}
    book = {
        "name": "book_appointment",
        "description": f"Book a {noun}. Only after the customer has chosen a free time and you know their full name.",
        "input_schema": {"type": "object", "properties": book_props, "required": ["service_id", "start"]},
    }
    return [search, faq, save_lead, availability, book] + common_tail


class ToolBox:
    def __init__(self, business: Business, store: Store, scheduler: Scheduler, crm: CRM):
        self.business = business
        self.store = store
        self.scheduler = scheduler
        self.crm = crm
        self.specs = build_specs(business)

    def run(self, wa_id: str, name: str, args: dict) -> dict:
        fn = getattr(self, f"_{name}", None)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            result = fn(wa_id, **(args or {}))
        except TypeError as exc:
            result = {"error": f"bad arguments: {exc}"}
        except Exception as exc:  # report to the model rather than crash the chat
            result = {"error": str(exc)}
        self.store.log(wa_id, f"tool:{name}", {"args": args, "result": result})
        return result

    # tools ------------------------------------------------------------

    def _search_listings(self, wa_id, area=None, max_rent=None, bedrooms=None, pets=None, deal=None):
        results = self.business.search_listings(area, max_rent, bedrooms, pets, deal)
        keys = ("id", "title", "deal", "type", "area", "bedrooms", "bedrooms_range", "bathrooms", "size_sqft", "rent", "price",
                "price_note", "available", "pet_friendly", "furnished", "features", "link")
        return {
            "count": len(results),
            "listings": [{k: item[k] for k in keys if k in item} for item in results[:5]],
            "currency": self.business.currency,
            "rent_is_per": self.business.rent_period,
        }

    def _search_services(self, wa_id, query=None, category=None, max_price=None):
        results = self.business.search_services(query, category, max_price)
        if not results and (query or category):
            return {"count": 0, "note": "Nothing matches. Don't guess; say so and offer what is on the menu or flag_for_team.",
                    "categories": self.business.categories()}
        keep = ("id", "name", "category", "price", "price_from", "duration", "description", "notes", "locations")
        return {"count": len(results), "services": [{k: x[k] for k in keep if k in x} for x in results],
                "currency": self.business.currency}

    def _search_faq(self, wa_id, question):
        hits = self.business.search_faq(question)
        if not hits:
            return {"found": False, "note": "Not in the FAQ. Do not guess: offer to pass this to a staff member."}
        return {"found": True, "answers": hits}

    def _save_lead(self, wa_id, **fields):
        required = self.business.required_fields
        previous = self.store.contact(wa_id)["lead_status"]
        lead = self.store.update_lead(wa_id, fields)
        missing = [f for f in required if not lead.get(f)]
        status = previous
        if status != "booked":
            status = "qualified" if not missing else "qualifying"
            self.store.set_lead_status(wa_id, status)
        self._sync_crm(wa_id, lead, status, note=status != previous and status == "qualified")
        return {"saved": lead, "status": status, "still_needed": missing}

    def _check_availability(self, wa_id, date=None):
        if date:
            day = _parse_date(date)
            slots = self.scheduler.slots_on(day)
            if not slots:
                slots = self.scheduler.next_slots(day, limit=6)
                note = f"No free slots on {date}; these are the next ones."
            else:
                note = None
        else:
            slots, note = self.scheduler.next_slots(limit=6), None
        if date and not note:
            # every free time that day, so "Tuesday at 2pm" can be found
            out = {"date": slots[0].strftime("%A %d %B"), "free_times": [s.strftime("%H:%M") for s in slots],
                   "book_with_start": f"{slots[0].date().isoformat()}T<time>"}
        else:
            out = {"slots": [{"start": s.isoformat(timespec="minutes"), "label": fmt_slot(s)} for s in slots[:8]]}
        if note:
            out["note"] = note
        return out

    def _book_appointment(self, wa_id, service_id="general", start=None, location=None):
        if service_id not in (None, "", "general") and not self.business.item(service_id):
            return {"booked": False, "error": f"No {self.business.item_noun} with id {service_id}. Use search_services, or 'general'."}
        if location and self.business.locations and location not in self.business.locations:
            return {"booked": False, "error": "location must be one of: " + ", ".join(self.business.locations)}
        return self._book(wa_id, service_id or "general", start, location)

    def _book_viewing(self, wa_id, listing_id, start):
        if not self.business.item(listing_id):
            return {"booked": False, "error": f"No listing {listing_id}"}
        return self._book(wa_id, listing_id, start, None)

    def _book(self, wa_id, item_id, start, location):
        title = self.business.item_title(item_id)
        noun = self.business.booking_noun
        contact = self.store.contact(wa_id)
        if not contact["lead"].get("name"):
            return {"booked": False, "error": "Ask for the customer's full name first, then save_lead."}
        try:
            when = datetime.fromisoformat(start)
        except ValueError:
            return {"booked": False, "error": "start must be YYYY-MM-DDTHH:MM"}
        if not self.scheduler.is_free(when):
            alt = self.scheduler.next_slots(when.date(), limit=4)
            return {
                "booked": False,
                "error": "That slot is not free.",
                "alternatives": [{"start": s.isoformat(timespec="minutes"), "label": fmt_slot(s)} for s in alt],
            }
        booking_id = self.store.add_booking(wa_id, item_id, when, self.scheduler.end_of(when))
        if booking_id is None:
            return {"booked": False, "error": "Someone just took that slot. Offer another."}
        extra = {"interested_in": self.business.item_title(item_id)} if item_id != "general" else {}
        if location:
            extra["location"] = location
        self.store.update_lead(wa_id, extra, status="booked")
        lead = self.store.contact(wa_id)["lead"]
        where = f" at {location}" if location else ""
        self._sync_crm(wa_id, lead, "booked", note=True, extra=f"{noun.capitalize()} booked: {title}{where} on {fmt_slot(when)}")
        if self.business.kind != "lettings":
            return {"booked": True, "booking_id": booking_id, "what": title, "when": fmt_slot(when),
                    "location": location or (self.business.locations[0] if len(self.business.locations) == 1 else None)}
        listing = self.business.item(item_id)
        return {
            "booked": True,
            "booking_id": booking_id,
            "listing": title,
            "when": fmt_slot(when),
            "meet_at": f"{listing['title'].split(',')[0]}, {listing['area']}",
        }

    def _flag_for_team(self, wa_id, question):
        self.store.set_attention(wa_id, question)
        return {"flagged": True, "tell_customer": "You've asked the team; they'll reply here during office hours. Keep helping with anything else."}

    def _handoff_to_human(self, wa_id, reason, summary):
        self.store.set_mode(wa_id, "human", reason)
        self.store.log(wa_id, "handoff", {"reason": reason, "summary": summary})
        return {
            "handed_off": True,
            "tell_customer": "A member of the team will reply here shortly"
                             + (f" ({self.business.data['office_hours_text']})." if self.business.data.get("office_hours_text") else "."),
        }

    # helpers ----------------------------------------------------------

    def _sync_crm(self, wa_id, lead, status, note=False, extra=None):
        contact = self.store.contact(wa_id)
        try:
            crm_id = self.crm.upsert_contact(wa_id, lead, status, contact.get("crm_id"))
            if crm_id and crm_id != contact.get("crm_id"):
                self.store.set_crm_id(wa_id, crm_id)
            if crm_id and note:
                body = lead_note(lead, status) + (f"\n{extra}" if extra else "")
                self.crm.add_note(crm_id, body)
            self.store.log(wa_id, "crm", {"crm": self.crm.name, "id": crm_id, "status": status})
        except Exception as exc:  # CRM outages must not break the chat
            self.store.log(wa_id, "crm_error", {"crm": self.crm.name, "error": str(exc)})


def _parse_date(value: str) -> date:
    return date.fromisoformat(value[:10])
