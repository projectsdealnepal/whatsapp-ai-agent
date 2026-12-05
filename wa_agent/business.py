"""The business the agent works for: profile, FAQ, listings and viewing hours."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Business:
    data: dict

    @classmethod
    def load(cls, path: str | Path) -> "Business":
        return cls(json.loads(Path(path).read_text()))

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def currency(self) -> str:
        return self.data.get("currency", "")

    @property
    def listings(self) -> list[dict]:
        return self.data.get("listings", [])

    def listing(self, listing_id: str) -> dict | None:
        return next((x for x in self.listings if x["id"].lower() == listing_id.lower()), None)

    def search_listings(
        self,
        area: str | None = None,
        max_rent: float | None = None,
        bedrooms: int | None = None,
        pets: bool | None = None,
    ) -> list[dict]:
        results = []
        for item in self.listings:
            if area and area.lower() not in item["area"].lower():
                continue
            if max_rent is not None and item["rent"] > max_rent:
                continue
            if bedrooms is not None and item["bedrooms"] != bedrooms:
                continue
            if pets and not item.get("pet_friendly"):
                continue
            results.append(item)
        return sorted(results, key=lambda x: x["rent"])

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


_STOP = {"the", "a", "an", "i", "do", "you", "is", "are", "to", "of", "and", "or", "for", "in", "on", "what", "my", "we", "can", "it", "have"}


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in _STOP:
            continue
        out.append(w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return out
