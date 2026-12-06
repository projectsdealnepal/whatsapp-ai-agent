"""SQLite (or Postgres, see pg.py) storage for contacts, messages, leads, bookings and an audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    wa_id TEXT PRIMARY KEY,
    profile_name TEXT,
    mode TEXT NOT NULL DEFAULT 'bot',          -- 'bot' or 'human'
    needs_attention INTEGER NOT NULL DEFAULT 0,
    handoff_reason TEXT,
    lead TEXT NOT NULL DEFAULT '{}',           -- JSON of qualification fields
    lead_status TEXT NOT NULL DEFAULT 'new',   -- new / qualifying / qualified / booked
    crm_id TEXT,
    last_inbound_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wa_id TEXT NOT NULL,
    direction TEXT NOT NULL,                   -- 'in' or 'out'
    author TEXT NOT NULL,                      -- 'customer', 'agent' or 'staff'
    text TEXT NOT NULL,
    wa_message_id TEXT UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wa_id TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed',
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
    ON bookings(start_at) WHERE status = 'confirmed';
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wa_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


_INTEGRITY: tuple = (sqlite3.IntegrityError,)


class Store:
    def __init__(self, path: str | Path, clock=datetime.now, database_url: str = "", schema: str = "main"):
        global _INTEGRITY
        if database_url:
            from . import pg
            _INTEGRITY = (sqlite3.IntegrityError, pg.IntegrityError)
            self.conn = pg.PgConnection(database_url, schema)
        else:
            if str(path) != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(path), check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()
        self.clock = clock

    def _now(self) -> str:
        return self.clock().isoformat(timespec="seconds")

    # contacts ---------------------------------------------------------

    def upsert_contact(self, wa_id: str, profile_name: str | None = None, inbound: bool = False) -> None:
        now = self._now()
        with self.lock, self.conn:
            self.conn.execute(
                """INSERT INTO contacts (wa_id, profile_name, updated_at, last_inbound_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(wa_id) DO UPDATE SET
                     profile_name = COALESCE(excluded.profile_name, contacts.profile_name),
                     updated_at = excluded.updated_at,
                     last_inbound_at = COALESCE(excluded.last_inbound_at, contacts.last_inbound_at)""",
                (wa_id, profile_name, now, now if inbound else None),
            )

    def contact(self, wa_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM contacts WHERE wa_id = ?", (wa_id,)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["lead"] = json.loads(out["lead"])
        out["needs_attention"] = bool(out["needs_attention"])
        return out

    def contacts(self) -> list[dict]:
        rows = self.conn.execute(
            """SELECT c.*, (SELECT text FROM messages m WHERE m.wa_id = c.wa_id ORDER BY m.id DESC LIMIT 1) AS last_text
               FROM contacts c ORDER BY needs_attention DESC, updated_at DESC"""
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["lead"] = json.loads(d["lead"])
            d["needs_attention"] = bool(d["needs_attention"])
            out.append(d)
        return out

    def update_lead(self, wa_id: str, fields: dict, status: str | None = None) -> dict:
        with self.lock, self.conn:
            current = self.contact(wa_id) or {"lead": {}}
            lead = {**current["lead"], **{k: v for k, v in fields.items() if v not in (None, "")}}
            self.conn.execute(
                "UPDATE contacts SET lead = ?, lead_status = COALESCE(?, lead_status), updated_at = ? WHERE wa_id = ?",
                (json.dumps(lead), status, self._now(), wa_id),
            )
        return lead

    def set_lead_status(self, wa_id: str, status: str) -> None:
        with self.lock, self.conn:
            self.conn.execute("UPDATE contacts SET lead_status = ? WHERE wa_id = ?", (status, wa_id))

    def set_crm_id(self, wa_id: str, crm_id: str) -> None:
        with self.lock, self.conn:
            self.conn.execute("UPDATE contacts SET crm_id = ? WHERE wa_id = ?", (crm_id, wa_id))

    def set_mode(self, wa_id: str, mode: str, reason: str | None = None) -> None:
        assert mode in ("bot", "human")
        with self.lock, self.conn:
            self.conn.execute(
                """UPDATE contacts SET mode = ?, needs_attention = ?, handoff_reason = ?, updated_at = ?
                   WHERE wa_id = ?""",
                (mode, 1 if (mode == "human" and reason) else 0, reason, self._now(), wa_id),
            )

    def set_attention(self, wa_id: str, reason: str) -> None:
        """Flag a chat for staff without taking it away from the AI."""
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE contacts SET needs_attention = 1, handoff_reason = ?, updated_at = ? WHERE wa_id = ?",
                (reason, self._now(), wa_id),
            )

    def clear_attention(self, wa_id: str) -> None:
        with self.lock, self.conn:
            self.conn.execute("UPDATE contacts SET needs_attention = 0 WHERE wa_id = ?", (wa_id,))

    def within_service_window(self, wa_id: str) -> bool:
        """WhatsApp allows free-form replies only within 24h of the customer's last message."""
        c = self.contact(wa_id)
        if not c or not c["last_inbound_at"]:
            return False
        return self.clock() - datetime.fromisoformat(c["last_inbound_at"]) < timedelta(hours=24)

    # messages ---------------------------------------------------------

    def add_message(self, wa_id: str, direction: str, author: str, text: str, wa_message_id: str | None = None) -> bool:
        """Returns False if this WhatsApp message id was already stored (Meta retries webhooks)."""
        try:
            with self.lock, self.conn:
                self.conn.execute(
                    "INSERT INTO messages (wa_id, direction, author, text, wa_message_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (wa_id, direction, author, text, wa_message_id, self._now()),
                )
                self.conn.execute("UPDATE contacts SET updated_at = ? WHERE wa_id = ?", (self._now(), wa_id))
            return True
        except _INTEGRITY:
            return False

    def messages(self, wa_id: str, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM (SELECT * FROM messages WHERE wa_id = ? ORDER BY id DESC LIMIT ?) AS recent ORDER BY id",
            (wa_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # bookings ---------------------------------------------------------

    def booked_starts(self) -> set[str]:
        rows = self.conn.execute("SELECT start_at FROM bookings WHERE status = 'confirmed'").fetchall()
        return {r["start_at"] for r in rows}

    def add_booking(self, wa_id: str, listing_id: str, start: datetime, end: datetime) -> int | None:
        try:
            with self.lock, self.conn:
                cur = self.conn.execute(
                    "INSERT INTO bookings (wa_id, listing_id, start_at, end_at, created_at) VALUES (?, ?, ?, ?, ?)",
                    (wa_id, listing_id, start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes"), self._now()),
                )
            return cur.lastrowid
        except _INTEGRITY:
            return None

    def bookings(self, wa_id: str | None = None) -> list[dict]:
        sql = "SELECT b.*, c.profile_name, c.lead FROM bookings b LEFT JOIN contacts c ON c.wa_id = b.wa_id"
        args: tuple = ()
        if wa_id:
            sql += " WHERE b.wa_id = ?"
            args = (wa_id,)
        rows = self.conn.execute(sql + " ORDER BY start_at", args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["lead"] = json.loads(d["lead"] or "{}")
            out.append(d)
        return out

    # audit ------------------------------------------------------------

    def log(self, wa_id: str | None, kind: str, detail: dict) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO events (wa_id, kind, detail, created_at) VALUES (?, ?, ?, ?)",
                (wa_id, kind, json.dumps(detail, default=str), self._now()),
            )

    def events(self, wa_id: str | None = None, limit: int = 100) -> list[dict]:
        sql, args = "SELECT * FROM events", ()
        if wa_id:
            sql += " WHERE wa_id = ?"
            args = (wa_id,)
        rows = self.conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]
