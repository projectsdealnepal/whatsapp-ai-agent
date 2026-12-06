"""HTTP layer: Meta webhook, staff dashboard API, the local simulator, and public try-it pages."""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .registry import Registry
from .scheduling import fmt_slot
from .service import Service, ServiceWindowClosed
from .whatsapp import Inbound, parse_webhook, verify_signature

STATIC = Path(__file__).parent / "static"


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class SimulateIn(BaseModel):
    wa_id: str = Field(pattern=r"^\d{6,15}$")
    name: str | None = None
    text: str = Field(min_length=1, max_length=4096)


class TryIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class RouteIn(BaseModel):
    phone: str = Field(min_length=6, max_length=20)
    business: str | None = None  # slug, or empty to remove the route


def create_app(settings: Settings | None = None, service: Service | None = None) -> FastAPI:
    settings = settings or load_settings()
    svc = service or Service(settings)
    registry = Registry(settings, svc, data_dir=Path(settings.db_path).parent)
    app = FastAPI(title="WhatsApp AI sales & support agent")
    app.state.service = svc
    app.state.registry = registry
    basic = HTTPBasic(auto_error=False)

    def staff(creds: HTTPBasicCredentials | None = Depends(basic)):
        if not settings.dashboard_password:
            if settings.enable_try:  # a public demo must never leave staff pages open
                raise HTTPException(503, "Set DASHBOARD_PASSWORD to use the staff dashboard on a public demo")
            return
        if not creds or not secrets.compare_digest(creds.password.encode(), settings.dashboard_password.encode()):
            raise HTTPException(401, "Login required", headers={"WWW-Authenticate": "Basic"})

    def pick(b: str | None) -> Service:
        """The dashboard's ?b=<slug> chooses a business; no slug means the main one."""
        if not b:
            return svc
        found = registry.get(b)
        if not found:
            raise HTTPException(404, "No such business")
        return found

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
            # Option B: a tester's phone number can be routed to "their" business
            tasks.add_task(registry.for_sender(msg.wa_id).handle_inbound, msg)
        return {"ok": True}  # answer Meta fast; the reply is sent in the background

    # Staff dashboard ------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def dashboard(_=Depends(staff)):
        return FileResponse(STATIC / "dashboard.html")

    @app.get("/api/status")
    def status(b: str | None = None, _=Depends(staff)):
        s = pick(b)
        return {
            "business": s.business.name,
            "model": settings.model_label,
            "whatsapp": "live" if settings.whatsapp_live else "local (messages not sent)",
            "crm": s.crm.name,
            "simulator": settings.enable_simulator,
            "businesses": registry.slugs(),
        }

    @app.get("/api/conversations")
    def conversations(b: str | None = None, _=Depends(staff)):
        return pick(b).store.contacts()

    @app.get("/api/conversations/{wa_id}")
    def conversation(wa_id: str, b: str | None = None, _=Depends(staff)):
        s = pick(b)
        _require(s, wa_id)
        return _state(s, wa_id)

    @app.post("/api/conversations/{wa_id}/takeover")
    def takeover(wa_id: str, b: str | None = None, _=Depends(staff)):
        s = pick(b)
        _require(s, wa_id)
        s.take_over(wa_id)
        return {"mode": "human"}

    @app.post("/api/conversations/{wa_id}/release")
    def release(wa_id: str, b: str | None = None, _=Depends(staff)):
        s = pick(b)
        _require(s, wa_id)
        s.release(wa_id)
        return {"mode": "bot"}

    @app.post("/api/conversations/{wa_id}/reply")
    def reply(wa_id: str, body: ReplyIn, b: str | None = None, _=Depends(staff)):
        s = pick(b)
        _require(s, wa_id)
        try:
            s.staff_reply(wa_id, body.text)
        except ServiceWindowClosed as exc:
            raise HTTPException(409, str(exc))
        return {"sent": True}

    @app.get("/api/bookings")
    def bookings(b: str | None = None, _=Depends(staff)):
        return _bookings(pick(b), None)

    # Option B: route a tester's WhatsApp number to a business --------------

    @app.get("/api/routes")
    def list_routes(_=Depends(staff)):
        return {"routes": registry.routes(), "businesses": registry.slugs()}

    @app.post("/api/routes")
    def set_route(body: RouteIn, _=Depends(staff)):
        try:
            return {"routes": registry.set_route(body.phone, body.business or None)}
        except KeyError:
            raise HTTPException(404, "No such business")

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
                registry.for_sender(msg.wa_id).handle_inbound(msg)
            return {"messages": registry.for_sender(body.wa_id).store.messages(body.wa_id)}

        @app.get("/api/simulate/{wa_id}")
        def simulate_read(wa_id: str):
            return {"messages": registry.for_sender(wa_id).store.messages(wa_id)}

    # Option A: public try-it pages (off unless ENABLE_TRY=1) ----------------

    if settings.enable_try:
        limits = TryLimits(settings, registry.kv)

        def visitor(slug: str, request: Request, response: Response) -> tuple[Service, str]:
            s = registry.get(slug)
            if not s:
                raise HTTPException(404, "No such demo")
            token = request.cookies.get("try_visitor") or ""
            if len(token) != 32:
                token = secrets.token_hex(16)
                response.set_cookie("try_visitor", token, max_age=30 * 86400, httponly=True, samesite="lax")
            return s, _visitor_wa_id(slug, token)

        @app.get("/try/{slug}", include_in_schema=False)
        def try_page(slug: str):
            if not registry.get(slug):
                raise HTTPException(404, "No such demo")
            return FileResponse(STATIC / "try.html")

        @app.get("/api/try/{slug}/info")
        def try_info(slug: str, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            biz = s.business
            return {
                "name": biz.name, "kind": biz.kind, "description": biz.data.get("description", ""),
                "examples": biz.examples, "demo_note": biz.data.get("demo_note", ""),
                "website": biz.data.get("source", {}).get("website"),
                "booking_noun": biz.booking_noun, "locations": biz.locations,
                "lead_fields": [{"name": "name", "required": True}] + [
                    {"name": f["name"], "required": bool(f.get("required"))} for f in biz.lead_fields if f["name"] != "name"],
                "limit": settings.try_msgs_per_visitor, "used": _used(s, wa),
            }

        @app.get("/api/try/{slug}/state")
        def try_state(slug: str, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            return _try_state(s, wa, settings)

        @app.post("/api/try/{slug}/send")
        def try_send(slug: str, body: TryIn, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            limits.check(s, wa, _client_ip(request))
            s.handle_inbound(Inbound(wa, f"try.{time.time_ns()}", body.text.strip(), "You"))
            return _try_state(s, wa, settings)

        @app.post("/api/try/{slug}/takeover")
        def try_takeover(slug: str, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            _require(s, wa)
            s.take_over(wa)
            return _try_state(s, wa, settings)

        @app.post("/api/try/{slug}/release")
        def try_release(slug: str, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            _require(s, wa)
            s.release(wa)
            return _try_state(s, wa, settings)

        @app.post("/api/try/{slug}/staff")
        def try_staff(slug: str, body: TryIn, request: Request, response: Response):
            s, wa = visitor(slug, request, response)
            _require(s, wa)
            s.staff_reply(wa, body.text.strip())
            return _try_state(s, wa, settings)

        @app.post("/api/try/{slug}/reset")
        def try_reset(slug: str, response: Response):
            if not registry.get(slug):
                raise HTTPException(404, "No such demo")
            response.set_cookie("try_visitor", secrets.token_hex(16), max_age=30 * 86400, httponly=True, samesite="lax")
            return {"reset": True}

    return app


class TryLimits:
    """Caps that keep a public demo from running up the API bill."""

    def __init__(self, settings: Settings, kv=None):
        self.s = settings
        self.kv = kv  # shared counters on serverless hosts, where memory isn't shared
        self.lock = threading.Lock()
        self.by_ip: dict[tuple[str, date], int] = defaultdict(int)
        self.total: dict[date, int] = defaultdict(int)

    def check(self, svc: Service, wa_id: str, ip: str) -> None:
        today = date.today()
        if _used(svc, wa_id) >= self.s.try_msgs_per_visitor:
            raise HTTPException(429, f"This demo allows {self.s.try_msgs_per_visitor} messages per chat. "
                                     "Press 'Start again' for a fresh chat.")
        if self.kv:
            if int(self.kv.get(f"ip:{today}:{ip}") or 0) >= self.s.try_msgs_per_ip_day:
                raise HTTPException(429, "Daily demo limit reached for your connection. Please try again tomorrow.")
            if int(self.kv.get(f"day:{today}") or 0) >= self.s.try_msgs_per_day:
                raise HTTPException(429, "The demo is very busy today. Please try again tomorrow.")
            self.kv.incr(f"ip:{today}:{ip}")
            self.kv.incr(f"day:{today}")
            return
        with self.lock:
            if self.by_ip[(ip, today)] >= self.s.try_msgs_per_ip_day:
                raise HTTPException(429, "Daily demo limit reached for your connection. Please try again tomorrow.")
            if self.total[today] >= self.s.try_msgs_per_day:
                raise HTTPException(429, "The demo is very busy today. Please try again tomorrow.")
            self.by_ip[(ip, today)] += 1
            self.total[today] += 1


def _visitor_wa_id(slug: str, token: str) -> str:
    digest = hashlib.sha256(f"{slug}:{token}".encode()).hexdigest()
    return "999" + str(int(digest[:15], 16))[-10:].zfill(10)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


def _used(svc: Service, wa_id: str) -> int:
    return sum(1 for m in svc.store.messages(wa_id, limit=500) if m["direction"] == "in")


def _require(svc: Service, wa_id: str) -> None:
    if not svc.store.contact(wa_id):
        raise HTTPException(404, "No such conversation")


def _bookings(svc: Service, wa_id: str | None) -> list[dict]:
    return [
        {**b, "listing_title": svc.business.item_title(b["listing_id"]),
         "label": fmt_slot(datetime.fromisoformat(b["start_at"]))}
        for b in svc.store.bookings(wa_id)
    ]


def _state(svc: Service, wa_id: str) -> dict:
    return {
        "contact": svc.store.contact(wa_id),
        "messages": svc.store.messages(wa_id),
        "bookings": _bookings(svc, wa_id),
        "activity": svc.store.events(wa_id, limit=40),
        "within_24h": svc.store.within_service_window(wa_id),
    }


def _try_state(svc: Service, wa_id: str, settings: Settings) -> dict:
    if not svc.store.contact(wa_id):
        return {"contact": None, "messages": [], "bookings": [], "activity": [], "used": 0,
                "limit": settings.try_msgs_per_visitor}
    return {**_state(svc, wa_id), "used": _used(svc, wa_id), "limit": settings.try_msgs_per_visitor}
