"""WhatsApp Cloud API: parse webhooks, check signatures, send messages."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

import httpx


@dataclass
class Inbound:
    wa_id: str
    message_id: str
    text: str
    profile_name: str | None = None
    kind: str = "text"


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Meta signs each webhook with X-Hub-Signature-256: sha256=<hmac of the raw body>."""
    if not app_secret:
        return True  # signature checking disabled (local development only)
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


_PLACEHOLDER = {
    "image": "[sent a photo]",
    "audio": "[sent a voice note]",
    "video": "[sent a video]",
    "document": "[sent a document]",
    "sticker": "[sent a sticker]",
    "location": "[shared a location]",
}


def parse_webhook(payload: dict) -> list[Inbound]:
    """Pull customer messages out of a webhook payload; ignores delivery/read statuses."""
    out: list[Inbound] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for msg in value.get("messages", []):
                kind = msg.get("type", "text")
                if kind == "text":
                    text = msg.get("text", {}).get("body", "")
                elif kind == "button":
                    text = msg.get("button", {}).get("text", "")
                elif kind == "interactive":
                    inter = msg.get("interactive", {})
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    text = reply.get("title", "")
                else:
                    caption = msg.get(kind, {}).get("caption") if isinstance(msg.get(kind), dict) else None
                    text = _PLACEHOLDER.get(kind, f"[sent a {kind} message]")
                    if caption:
                        text += f" {caption}"
                out.append(
                    Inbound(
                        wa_id=msg["from"],
                        message_id=msg["id"],
                        text=text,
                        profile_name=names.get(msg["from"]),
                        kind=kind,
                    )
                )
    return out


class Sender:
    """Sends nothing; keeps an outbox. Used in local development and tests."""

    def __init__(self):
        self.outbox: list[tuple[str, str]] = []

    def send_text(self, to: str, body: str) -> str | None:
        self.outbox.append((to, body))
        return None

    def mark_read(self, message_id: str) -> None:
        return None


class CloudAPISender(Sender):
    def __init__(self, token: str, phone_number_id: str, version: str = "v21.0", client: httpx.Client | None = None):
        super().__init__()
        self.url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
        self.client = client or httpx.Client(timeout=15, headers={"Authorization": f"Bearer {token}"})

    def send_text(self, to: str, body: str) -> str | None:
        r = self.client.post(
            self.url,
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {"preview_url": False, "body": body[:4096]},
            },
        )
        r.raise_for_status()
        self.outbox.append((to, body))
        return r.json().get("messages", [{}])[0].get("id")

    def mark_read(self, message_id: str) -> None:
        try:
            self.client.post(
                self.url,
                json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id},
            )
        except httpx.HTTPError:
            pass
