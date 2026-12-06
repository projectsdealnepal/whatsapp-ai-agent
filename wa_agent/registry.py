"""Several businesses on one server.

Each file in businesses/ (e.g. businesses/infinity-dental.json) is one business with its own
database. They share the AI model, the WhatsApp sender and the CRM.

Used by the /try/<slug> pages (Option A) and by phone-number routing on the real WhatsApp
number (Option B): routes.json maps a tester's phone number to the business they should talk to.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .business import Business
from .config import Settings
from .crm import CRM
from .service import Service

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")


class Registry:
    def __init__(self, settings: Settings, default: Service, data_dir: str | Path):
        self.settings = settings
        self.default = default
        self.dir = Path(settings.businesses_dir)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._services: dict[str, Service] = {}
        self._lock = threading.Lock()
        self.routes_file = self.data_dir / "routes.json"
        self.kv = None
        if settings.database_url:  # serverless: routes must outlive the instance
            from .pg import PgKV
            self.kv = PgKV(settings.database_url)

    # businesses -----------------------------------------------------------

    def slugs(self) -> list[str]:
        if not self.dir.exists():
            return []
        return sorted(p.stem for p in self.dir.glob("*.json") if SLUG.match(p.stem))

    def get(self, slug: str) -> Service | None:
        if not SLUG.match(slug or ""):
            return None
        path = self.dir / f"{slug}.json"
        if not path.exists():
            return None
        with self._lock:
            svc = self._services.get(slug)
            if svc is None:
                svc = Service(
                    self.settings,
                    client=self.default.client,
                    sender=self.default.sender,
                    crm=CRM(),  # demo businesses never write to the real CRM
                    business=Business.load(path),
                    db_path=str(self.data_dir / f"{slug}.db"),
                )
                self._services[slug] = svc
            return svc

    # Option B: which business a WhatsApp number talks to ----------------------

    def routes(self) -> dict[str, str]:
        if self.kv:
            return json.loads(self.kv.get("routes") or "{}")
        if self.routes_file.exists():
            return json.loads(self.routes_file.read_text())
        return {}

    def set_route(self, phone: str, slug: str | None) -> dict[str, str]:
        phone = re.sub(r"\D", "", phone)
        routes = self.routes()
        if slug:
            if not self.get(slug):
                raise KeyError(slug)
            routes[phone] = slug
        else:
            routes.pop(phone, None)
        if self.kv:
            self.kv.set("routes", json.dumps(routes))
        else:
            self.routes_file.write_text(json.dumps(routes, indent=2))
        return routes

    def for_sender(self, wa_id: str) -> Service:
        slug = self.routes().get(re.sub(r"\D", "", wa_id))
        return (self.get(slug) if slug else None) or self.default
