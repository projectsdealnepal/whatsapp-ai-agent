"""Wires everything together and handles each inbound message."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict

from .agent import Agent
from .business import Business
from .config import Settings
from .crm import CRM, make_crm
from .llm import make_client
from .scheduling import Scheduler
from .store import Store
from .tools import ToolBox
from .whatsapp import CloudAPISender, Inbound, Sender

log = logging.getLogger("wa_agent")


class ServiceWindowClosed(Exception):
    """WhatsApp only allows free-form messages within 24h of the customer's last message."""


class Service:
    def __init__(self, settings: Settings, client=None, sender: Sender | None = None, crm: CRM | None = None,
                 business: Business | None = None, db_path: str | None = None):
        self.settings = settings
        self.business = business or Business.load(settings.business_file)
        self.store = Store(db_path or settings.db_path, clock=settings.now, database_url=settings.database_url,
                           schema=self.business.slug if business is not None else "main")
        self.scheduler = Scheduler(self.business.hours, self.store.booked_starts, settings.now)
        self.crm = crm or make_crm(settings.hubspot_token)
        self.tools = ToolBox(self.business, self.store, self.scheduler, self.crm)
        self.client = client if client is not None else make_client(settings)
        self.agent = Agent(self.client, settings.model, self.business, self.store, self.tools, settings.now)
        if sender is not None:
            self.sender = sender
        elif settings.whatsapp_live:
            self.sender = CloudAPISender(settings.whatsapp_token, settings.whatsapp_phone_number_id, settings.graph_api_version)
        else:
            self.sender = Sender()
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

    # inbound ------------------------------------------------------------

    def handle_inbound(self, msg: Inbound) -> str | None:
        """Store the message and, unless a person has taken over, reply. Returns the reply text."""
        self.store.upsert_contact(msg.wa_id, msg.profile_name, inbound=True)
        if not self.store.add_message(msg.wa_id, "in", "customer", msg.text, msg.message_id):
            return None  # duplicate delivery from Meta
        self.sender.mark_read(msg.message_id)

        with self._locks[msg.wa_id]:
            contact = self.store.contact(msg.wa_id)
            if contact["mode"] == "human":
                self.store.log(msg.wa_id, "waiting_for_staff", {"text": msg.text})
                self.store.set_mode(msg.wa_id, "human", contact["handoff_reason"] or "new message")
                return None
            last = self.store.messages(msg.wa_id, limit=1)
            if last and last[-1]["direction"] == "out":
                return None  # an earlier reply already covered this message
            try:
                reply = self.agent.reply(msg.wa_id)
            except Exception as exc:
                log.exception("agent failed")
                self.store.log(msg.wa_id, "agent_error", {"error": str(exc)})
                self.store.set_mode(msg.wa_id, "human", "agent error")
                reply_text = "Sorry, I'm having trouble right now. A member of the team will reply shortly."
                self._send(msg.wa_id, reply_text, "agent")
                return reply_text
            self._send(msg.wa_id, reply.text, "agent")
            return reply.text

    # staff actions --------------------------------------------------------

    def staff_reply(self, wa_id: str, text: str) -> None:
        if not self.store.within_service_window(wa_id):
            raise ServiceWindowClosed(
                "More than 24 hours since the customer's last message. WhatsApp only allows an approved template now."
            )
        contact = self.store.contact(wa_id)
        if contact["mode"] != "human":
            self.store.set_mode(wa_id, "human", None)
        self.store.clear_attention(wa_id)
        self._send(wa_id, text, "staff")

    def take_over(self, wa_id: str) -> None:
        self.store.set_mode(wa_id, "human", None)
        self.store.log(wa_id, "takeover", {})

    def release(self, wa_id: str) -> None:
        self.store.set_mode(wa_id, "bot", None)
        self.store.log(wa_id, "release", {})

    # helpers --------------------------------------------------------------

    def _send(self, wa_id: str, text: str, author: str) -> None:
        msg_id = self.sender.send_text(wa_id, text)
        self.store.add_message(wa_id, "out", author, text, msg_id)
