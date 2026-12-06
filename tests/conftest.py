import json
import os
from datetime import datetime, timedelta


import pytest
from fastapi.testclient import TestClient

from wa_agent.app import create_app
from wa_agent.config import ROOT, Settings
from wa_agent.crm import CRM
from wa_agent.llm import ScriptedClient
from wa_agent.service import Service
from wa_agent.whatsapp import Sender

DEMO_SCRIPT = json.loads((ROOT / "data" / "demo_script.json").read_text())
PRIYA = "447700900123"
TOM = "447700900456"


class Clock:
    def __init__(self, start="2026-12-05T10:00"):
        self.t = datetime.fromisoformat(start)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class FakeCRM(CRM):
    name = "fake"

    def __init__(self):
        self.contacts, self.notes = {}, []

    def upsert_contact(self, wa_id, lead, status, crm_id):
        cid = crm_id or f"c{len(self.contacts) + 1}"
        self.contacts[cid] = {"wa_id": wa_id, "lead": dict(lead), "status": status}
        return cid

    def add_note(self, crm_id, text):
        self.notes.append((crm_id, text))


@pytest.fixture
def clock():
    return Clock()


PG_URL = os.environ.get("TEST_DATABASE_URL", "")


def _reset_pg():
    """Run the suite on Postgres too: TEST_DATABASE_URL=postgresql://... pytest"""
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        for (name,) in c.execute("SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' "
                                 "AND nspname NOT IN ('information_schema', 'public')").fetchall():
            c.execute(f'DROP SCHEMA "{name}" CASCADE')
        c.execute("DROP TABLE IF EXISTS wa_kv")


@pytest.fixture
def make_env(tmp_path, clock):
    if PG_URL:
        _reset_pg()
        overrides_pg = {"database_url": PG_URL}
    else:
        overrides_pg = {}

    def make(script=None, **overrides):
        overrides = {**overrides_pg, **overrides}
        settings = Settings(
            db_path=str(tmp_path / "t.db"),
            business_file=str(ROOT / "data" / "business.json"),
            whatsapp_verify_token="verify-me",
            enable_simulator=True,
            **overrides,
        )
        settings.now = clock  # controllable time
        sender, crm = Sender(), FakeCRM()
        client = ScriptedClient(script if script is not None else DEMO_SCRIPT)
        svc = Service(settings, client=client, sender=sender, crm=crm)
        http = TestClient(create_app(settings, svc))
        return svc, http, sender, crm

    return make


def webhook(wa_id, text, msg_id, name="Test"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "441610000000", "phone_number_id": "123"},
            "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
            "messages": [{"from": wa_id, "id": msg_id, "timestamp": "1764928800", "type": "text", "text": {"body": text}}],
        }}]}],
    }



