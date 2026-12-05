"""CRM sync. Leads always live in the local database; HubSpot is mirrored when a token is set."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

HUBSPOT = "https://api.hubapi.com"

STATUS_MAP = {  # our lead status -> HubSpot hs_lead_status
    "new": "NEW",
    "qualifying": "OPEN",
    "qualified": "IN_PROGRESS",
    "booked": "IN_PROGRESS",
}


class CRM:
    """Interface: upsert a contact, then attach a note."""

    name = "local"

    def upsert_contact(self, wa_id: str, lead: dict, status: str, crm_id: str | None) -> str | None:
        return crm_id or f"local-{wa_id}"

    def add_note(self, crm_id: str, text: str) -> None:
        return None


class HubSpotCRM(CRM):
    name = "hubspot"

    def __init__(self, token: str, client: httpx.Client | None = None):
        self.client = client or httpx.Client(
            base_url=HUBSPOT, timeout=15, headers={"Authorization": f"Bearer {token}"}
        )

    def _find_by_phone(self, phone: str) -> str | None:
        r = self.client.post(
            "/crm/v3/objects/contacts/search",
            json={"filterGroups": [{"filters": [{"propertyName": "phone", "operator": "EQ", "value": phone}]}], "limit": 1},
        )
        r.raise_for_status()
        results = r.json().get("results", [])
        return results[0]["id"] if results else None

    def upsert_contact(self, wa_id: str, lead: dict, status: str, crm_id: str | None) -> str | None:
        phone = "+" + wa_id.lstrip("+")
        first, _, last = (lead.get("name") or "").partition(" ")
        props = {
            "phone": phone,
            "lifecyclestage": "lead",
            "hs_lead_status": STATUS_MAP.get(status, "NEW"),
        }
        if first:
            props["firstname"] = first
        if last:
            props["lastname"] = last
        if lead.get("email"):
            props["email"] = lead["email"]
        crm_id = crm_id or self._find_by_phone(phone)
        if crm_id:
            props.pop("lifecyclestage")  # HubSpot refuses moving lifecycle backwards
            r = self.client.patch(f"/crm/v3/objects/contacts/{crm_id}", json={"properties": props})
        else:
            r = self.client.post("/crm/v3/objects/contacts", json={"properties": props})
        r.raise_for_status()
        return r.json()["id"]

    def add_note(self, crm_id: str, text: str) -> None:
        r = self.client.post(
            "/crm/v3/objects/notes",
            json={
                "properties": {
                    "hs_note_body": text,
                    "hs_timestamp": datetime.now(timezone.utc).isoformat(),
                },
                "associations": [
                    {
                        "to": {"id": crm_id},
                        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 202}],
                    }
                ],
            },
        )
        r.raise_for_status()


def lead_note(lead: dict, status: str) -> str:
    lines = [f"WhatsApp lead ({status})"]
    for key, value in lead.items():
        lines.append(f"{key.replace('_', ' ').title()}: {value}")
    return "\n".join(lines)


def make_crm(token: str) -> CRM:
    return HubSpotCRM(token) if token else CRM()

