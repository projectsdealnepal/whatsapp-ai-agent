"""Settings, read from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_STARTED = datetime.now()


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Settings:
    # Claude
    anthropic_api_key: str = ""
    model: str = "claude-sonnet-5-5"
    # Gemini (optional alternative to Claude)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_thinking: str = "low"
    # 'auto' (Claude if its key is set, else Gemini), 'anthropic' or 'gemini'
    llm_provider: str = "auto"
    # Replay recorded model turns instead of calling Claude (tests and the demo video)
    script_file: str = ""

    # WhatsApp Cloud API (Meta)
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "change-me"
    whatsapp_app_secret: str = ""
    graph_api_version: str = "v21.0"

    # HubSpot (optional)
    hubspot_token: str = ""

    # Staff dashboard
    dashboard_password: str = ""

    # Storage and business profile
    db_path: str = str(ROOT / "data" / "agent.db")
    business_file: str = str(ROOT / "data" / "business.json")

    # Other businesses (one JSON file each) for /try pages and number routing
    businesses_dir: str = str(ROOT / "businesses")
    # Public try-it pages: on/off and limits that protect the API key
    database_url: str = ""
    enable_try: bool = False
    try_msgs_per_visitor: int = 25
    try_msgs_per_ip_day: int = 80
    try_msgs_per_day: int = 800

    # Fixed clock for demos and tests, e.g. 2026-12-05T10:00
    fixed_now: str = ""

    # Enables /simulator and /api/simulate (never on in production)
    enable_simulator: bool = False

    extra: dict = field(default_factory=dict)

    def resolved_provider(self) -> str | None:
        p = (self.llm_provider or "auto").lower()
        if p == "gemini" and self.gemini_api_key:
            return "gemini"
        if p == "anthropic" and self.anthropic_api_key:
            return "anthropic"
        if p == "auto":
            if self.anthropic_api_key:
                return "anthropic"
            if self.gemini_api_key:
                return "gemini"
        return None

    @property
    def model_label(self) -> str:
        if self.script_file:
            return "demo script (no API key)"
        p = self.resolved_provider()
        return {"anthropic": self.model, "gemini": self.gemini_model}.get(p, "not configured")

    @property
    def whatsapp_live(self) -> bool:
        return bool(self.whatsapp_token and self.whatsapp_phone_number_id)

    def now(self) -> datetime:
        if self.fixed_now:
            # the clock starts at FIXED_NOW and then runs normally
            return datetime.fromisoformat(self.fixed_now) + (datetime.now() - _STARTED)
        return datetime.now()


def load_settings(env_file: Path | None = None) -> Settings:
    _load_dotenv(env_file or ROOT / ".env")
    e = os.environ.get
    return Settings(
        anthropic_api_key=e("ANTHROPIC_API_KEY", ""),
        model=e("CLAUDE_MODEL", "claude-sonnet-5-5"),
        script_file=e("SCRIPT_FILE", ""),
        gemini_api_key=e("GEMINI_API_KEY", ""),
        gemini_model=e("GEMINI_MODEL", "gemini-3.8-flash"),
        gemini_thinking=e("GEMINI_THINKING", "low"),
        llm_provider=e("LLM_PROVIDER", "auto"),
        whatsapp_token=e("WHATSAPP_TOKEN", ""),
        whatsapp_phone_number_id=e("WHATSAPP_PHONE_NUMBER_ID", ""),
        whatsapp_verify_token=e("WHATSAPP_VERIFY_TOKEN", "change-me"),
        whatsapp_app_secret=e("WHATSAPP_APP_SECRET", ""),
        graph_api_version=e("GRAPH_API_VERSION", "v21.0"),
        hubspot_token=e("HUBSPOT_TOKEN", ""),
        dashboard_password=e("DASHBOARD_PASSWORD", ""),
        db_path=e("DB_PATH", "/tmp/wa-agent/agent.db" if e("VERCEL") else str(ROOT / "data" / "agent.db")),
        business_file=e("BUSINESS_FILE", str(ROOT / "data" / "business.json")),
        fixed_now=e("FIXED_NOW", ""),
        enable_simulator=e("ENABLE_SIMULATOR", "").lower() in ("1", "true", "yes"),
        businesses_dir=e("BUSINESSES_DIR", str(ROOT / "businesses")),
        database_url=e("DATABASE_URL") or e("POSTGRES_URL") or "",
        enable_try=e("ENABLE_TRY", "").lower() in ("1", "true", "yes"),
        try_msgs_per_visitor=int(e("TRY_MSGS_PER_VISITOR", "25")),
        try_msgs_per_ip_day=int(e("TRY_MSGS_PER_IP_DAY", "80")),
        try_msgs_per_day=int(e("TRY_MSGS_PER_DAY", "800")),
    )
