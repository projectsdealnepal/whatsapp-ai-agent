"""HTTP layer: Meta webhook, staff dashboard API, and the local chat simulator."""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .scheduling import fmt_slot
from .service import Service, ServiceWindowClosed
from .whatsapp import parse_webhook, verify_signature

STATIC = Path(__file__).parent / "static"


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class SimulateIn(BaseModel):
    wa_id: str = Field(pattern=r"^\d{6,15}$")
    name: str | None = None
    text: str = Field(min_length=1, max_length=4096)


def create_app(settings: Settings | None = None, service: Service | None = None) -> FastAPI:
    settings = settings or load_settings()
    svc = service or Service(settings)
    app = FastAPI(title="WhatsApp AI sales & support agent")
    app.state.service = svc
    basic = HTTPBasic(auto_error=False)

    def staff(creds: HTTPBasicCredentials | None = Depends(basic)):
        if not settings.dashboard_password:
            return
        if not creds or not secrets.compare_digest(creds.password.encode(), settings.dashboard_password.encode()):
            raise HTTPException(401, "Login required", headers={"WWW-Authenticate": "Basic"})

    # Meta webhook ---------------------------------------------------------

    @app.get("/webhook")
    def verify(
        mode: str = Query(alias="hub.mode"),
        token: str = Query(alias="hub.verify_token"),
        challenge: str = Query(alias="hub.challenge"),
    ):
        if mode == "subscribe" and secrets.compare_digest(token, settings.whatsapp_verify_token):
            return PlainTextResponse(challenge)
        raise HTTPException(403, "Verification failed")

    @app.post("/webhook")
    async def receive(request: Request, tasks: BackgroundTasks):
        body = await request.body()
        if not verify_signature(settings.whatsapp_app_secret, body, request.headers.get("X-Hub-Signature-256")):
            raise HTTPException(401, "Bad signature")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(400, "Invalid JSON")
        for msg in parse_webhook(payload):
            tasks.add_task(svc.handle_inbound, msg)
        return {"ok": True}  # answer Meta fast; the reply is sent in the background

    # Staff dashboard ------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def dashboard(_=Depends(staff)):
        return FileResponse(STATIC / "dashboard.html")

    @app.get("/api/status")
    def status(_=Depends(staff)):
        return {
            "business": svc.business.name,
            "model": settings.model if not settings.script_file else "demo script (no API key)",
            "whatsapp": "live" if settings.whatsapp_live else "local (messages not sent)",
            "crm": svc.crm.name,
            "simulator": settings.enable_simulator,
        }

    @app.get("/api/conversations")
    def conversations(_=Depends(staff)):
        return svc.store.contacts()

    @app.get("/api/conversations/{wa_id}")
    def conversation(wa_id: str, _=Depends(staff)):
        contact = svc.store.contact(wa_id)
        if not contact:
            raise HTTPException(404, "No such conversation")
        return {
            "contact": contact,
            "messages": svc.store.messages(wa_id),
            "bookings": _bookings(svc, wa_id),
            "activity": svc.store.events(wa_id, limit=40),
            "within_24h": svc.store.within_service_window(wa_id),
        }

    @app.post("/api/conversations/{wa_id}/takeover")
    def takeover(wa_id: str, _=Depends(staff)):
        _require(svc, wa_id)
        svc.take_over(wa_id)
        return {"mode": "human"}

    @app.post("/api/conversations/{wa_id}/release")
    def release(wa_id: str, _=Depends(staff)):
        _require(svc, wa_id)
        svc.release(wa_id)
        return {"mode": "bot"}

    @app.post("/api/conversations/{wa_id}/reply")
    def reply(wa_id: str, body: ReplyIn, _=Depends(staff)):
        _require(svc, wa_id)
        try:
            svc.staff_reply(wa_id, body.text)
        except ServiceWindowClosed as exc:
            raise HTTPException(409, str(exc))
        return {"sent": True}

    @app.get("/api/bookings")
    def bookings(_=Depends(staff)):
        return _bookings(svc, None)

    # Local simulator (off unless ENABLE_SIMULATOR=1) -----------------------

    if settings.enable_simulator:

        @app.get("/simulator", include_in_schema=False)
        def simulator():
            return FileResponse(STATIC / "simulator.html")

        @app.post("/api/simulate")
        def simulate(body: SimulateIn):
            payload = {
                "entry": [{"changes": [{"value": {
                    "contacts": [{"wa_id": body.wa_id, "profile": {"name": body.name or body.wa_id}}],
                    "messages": [{"from": body.wa_id, "id": f"sim.{time.time_ns()}", "type": "text", "text": {"body": body.text}}],
                }}]}]
            }
            for msg in parse_webhook(payload):
                svc.handle_inbound(msg)
            return {"messages": svc.store.messages(body.wa_id)}

        @app.get("/api/simulate/{wa_id}")
        def simulate_read(wa_id: str):
            return {"messages": svc.store.messages(wa_id)}

    return app


def _require(svc: Service, wa_id: str) -> None:
    if not svc.store.contact(wa_id):
        raise HTTPException(404, "No such conversation")


def _bookings(svc: Service, wa_id: str | None) -> list[dict]:
    from datetime import datetime

    out = []
    for b in svc.store.bookings(wa_id):
        listing = svc.business.listing(b["listing_id"]) or {}
        out.append({
            **b,
            "listing_title": listing.get("title", b["listing_id"]),
            "label": fmt_slot(datetime.fromisoformat(b["start_at"])),
        })
    return out
