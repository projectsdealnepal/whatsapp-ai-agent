"""The business the agent works for: profile, FAQ, what it sells, opening hours and rules.

Two kinds of business are supported:
- "lettings": property listings (bedrooms, rent, area) and viewings
- "services": a menu of treatments/services (clinics, studios, salons, agencies) and appointments
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

LETTINGS_LEAD_FIELDS = [
    {"name": "bedrooms", "type": "integer", "description": "Bedrooms wanted", "required": True},
    {"name": "max_rent", "type": "number", "description": "Monthly budget", "required": True},
    {"name": "area", "type": "string", "description": "Preferred area", "required": True},
    {"name": "move_in", "type": "string", "description": "Move-in date, YYYY-MM-DD", "required": True},
    {"name": "occupants", "type": "string", "description": "Who will live there"},
    {"name": "employment", "type": "string", "description": "Work situation"},
    {"name": "pets", "type": "string", "description": "Any pets"},
]

SERVICES_LEAD_FIELDS = [
    {"name": "interest", "type": "string", "description": "Treatment or service they want", "required": True},
    {"name": "timescale", "type": "string", "description": "When they'd like to start"},
]


@dataclass
class Business:
    data: dict
    slug: str = "default"

    @classmethod
    def load(cls, path: str | Path) -> "Business":
        path = Path(path)
        return cls(json.loads(path.read_text()), slug=path.stem)

    # basics -------------------------------------------------------------

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def currency(self) -> str:
        return self.data.get("currency", "")

    @property
    def kind(self) -> str:
        return self.data.get("kind") or ("lettings" if self.data.get("listings") else "services")

    @property
    def hours(self) -> dict:
        return self.data.get("booking_hours") or self.data.get("viewing_hours") or {}

    @property
    def booking_noun(self) -> str:
        return self.data.get("booking", {}).get("noun") or ("viewing" if self.kind == "lettings" else "appointment")

    @property
    def item_noun(self) -> str:
        return self.data.get("booking", {}).get("item_noun") or ("property" if self.kind == "lettings" else "treatment")

    @property
    def customer_noun(self) -> str:
        return self.data.get("booking", {}).get("customer_noun") or ("renters" if self.kind == "lettings" else "customers")

    @property
    def locations(self) -> list[str]:
        return self.data.get("locations", [])

    @property
    def rules(self) -> list[str]:
        return self.data.get("assistant_rules", [])

    @property
    def examples(self) -> list[str]:
        return self.data.get("examples", [])

    @property
    def lead_fields(self) -> list[dict]:
        if "lead_fields" in self.data:
            return self.data["lead_fields"]
        if self.kind == "lettings":
            required = set(self.data.get("qualification", {}).get("required", []))
            if required:
                return [{**f, "required": f["name"] in required} for f in LETTINGS_LEAD_FIELDS]
            return LETTINGS_LEAD_FIELDS
        return SERVICES_LEAD_FIELDS

    @property
    def required_fields(self) -> list[str]:
        """Always the customer's name, plus whatever the business marks as required."""
        return ["name"] + [f["name"] for f in self.lead_fields if f.get("required") and f["name"] != "name"]

    # catalogue ----------------------------------------------------------

    @property
    def listings(self) -> list[dict]:
        return self.data.get("listings", [])

    @property
    def services(self) -> list[dict]:
        return self.data.get("services", [])

    def listing(self, listing_id: str) -> dict | None:
        return self.item(listing_id)

    def item(self, item_id: str | None) -> dict | None:
        if not item_id:
            return None
        for x in self.listings + self.services:
            if x["id"].lower() == str(item_id).lower():
                return x
        return None

    def item_title(self, item_id: str | None) -> str:
        it = self.item(item_id)
        if it:
            return it.get("title") or it.get("name") or it["id"]
        return f"General {self.booking_noun}" if not item_id or item_id == "general" else str(item_id)

    @property
    def rent_period(self) -> str:
        return self.data.get("rent_period", "month")

    @property
    def deals(self) -> list[str]:
        """'rent' and/or 'sale': what the agency's listings offer."""
        return sorted({x.get("deal", "rent") for x in self.listings}) or ["rent"]

    @staticmethod
    def amount(item: dict) -> float:
        return item.get("rent") if item.get("rent") is not None else item.get("price", 0)

    def search_listings(self, area=None, max_rent=None, bedrooms=None, pets=None, deal=None) -> list[dict]:
        results = []
        for item in self.listings:
            if deal and item.get("deal", "rent") != deal:
                continue
            if area and area.lower() not in (item["area"] + " " + item.get("title", "")).lower():
                continue
            if max_rent is not None and self.amount(item) > max_rent:
                continue
            rng = item.get("bedrooms_range")
            if bedrooms is not None and (not (rng[0] <= bedrooms <= rng[1]) if rng else item.get("bedrooms") != bedrooms):
                continue
            if pets and not item.get("pet_friendly"):
                continue
            results.append(item)
        return sorted(results, key=self.amount)

    def search_services(self, query: str | None = None, category: str | None = None,
                        max_price: float | None = None, limit: int = 6) -> list[dict]:
        words = set(_words(query or ""))
        scored = []
        for item in self.services:
            if category and category.lower() not in item.get("category", "").lower():
                continue
            price = item.get("price_from")
            if max_price is not None and isinstance(price, (int, float)) and price > max_price:
                continue
            if words:
                text = " ".join([item.get("name", ""), item.get("category", ""), item.get("description", ""),
                                 " ".join(item.get("aliases", []))])
                strong = set(_words(item.get("name", ""))) | set(_words(" ".join(item.get("aliases", []))))
                score = len(words & set(_words(text))) + 2 * len(words & strong) + (3 if any(
                    query.lower().strip() == a.lower() for a in item.get("aliases", [])) else 0)
                if not score:
                    continue
            else:
                score = 0
            scored.append((score, item))
        scored.sort(key=lambda x: -x[0])
        return [item for _, item in scored[:limit]]

    def categories(self) -> list[str]:
        return sorted({s.get("category", "") for s in self.services if s.get("category")})

    def search_faq(self, query: str, limit: int = 3) -> list[dict]:
        """Keyword overlap, with matches in the question counting double. Enough for a short FAQ."""
        words = set(_words(query))
        scored = []
        for item in self.data.get("faq", []):
            score = 2 * len(words & set(_words(item["q"]))) + len(words & set(_words(item["a"])))
            if score:
                scored.append((score, item))
        scored.sort(key=lambda x: -x[0])
        return [item for _, item in scored[:limit]]


_STOP = {"the", "a", "an", "i", "do", "you", "is", "are", "to", "of", "and", "or", "for", "in", "on", "what", "my",
         "we", "can", "it", "have", "how", "much", "does", "your", "me", "with", "about", "any"}


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in _STOP:
            continue
        out.append(w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return out
