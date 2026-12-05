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

    # Fixed clock for demos and tests, e.g. 2026-12-05T10:00
    fixed_now: str = ""

    # Enables /simulator and /api/simulate (never on in production)
    enable_simulator: bool = False

    extra: dict = field(default_factory=dict)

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
        whatsapp_token=e("WHATSAPP_TOKEN", ""),
        whatsapp_phone_number_id=e("WHATSAPP_PHONE_NUMBER_ID", ""),
        whatsapp_verify_token=e("WHATSAPP_VERIFY_TOKEN", "change-me"),
        whatsapp_app_secret=e("WHATSAPP_APP_SECRET", ""),
        graph_api_version=e("GRAPH_API_VERSION", "v21.0"),
        hubspot_token=e("HUBSPOT_TOKEN", ""),
        dashboard_password=e("DASHBOARD_PASSWORD", ""),
        db_path=e("DB_PATH", str(ROOT / "data" / "agent.db")),
        business_file=e("BUSINESS_FILE", str(ROOT / "data" / "business.json")),
        fixed_now=e("FIXED_NOW", ""),
        enable_simulator=e("ENABLE_SIMULATOR", "").lower() in ("1", "true", "yes"),
    )
