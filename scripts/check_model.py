"""Check that the AI model answers: one tiny request, timed, plus the Gemini models your key can use.

    python3 scripts/check_model.py
"""

import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wa_agent.config import load_settings  # noqa: E402
from wa_agent.llm import make_client  # noqa: E402

s = load_settings()
s.script_file = ""
provider = s.resolved_provider()
print(f"Provider: {provider}   model: {s.model_label}")
if not provider:
    sys.exit("No key found. Add GEMINI_API_KEY or ANTHROPIC_API_KEY to .env")

if provider == "gemini":
    try:
        r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models",
                      params={"pageSize": 200}, headers={"x-goog-api-key": s.gemini_api_key}, timeout=20)
        if r.status_code != 200:
            print(f"Listing models failed: {r.status_code} {r.text[:300]}")
        else:
            names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
            chat = sorted(n for n in names if n.startswith("gemini"))
            print(f"Your key can use {len(chat)} Gemini models, e.g.: {', '.join(chat[-12:])}")
            if s.gemini_model not in names:
                print(f"!! '{s.gemini_model}' is NOT in that list. Set GEMINI_MODEL in .env to one that is.")
    except httpx.HTTPError as exc:
        print(f"Could not reach Google's API: {exc!r}")

client = make_client(s)
t = time.time()
try:
    resp = client.messages.create(model=s.model, max_tokens=50, system="Reply in five words or fewer.",
                                  tools=[], messages=[{"role": "user", "content": "Say hello"}])
    text = " ".join(getattr(b, "text", "") for b in resp.content)
    print(f"OK in {time.time() - t:.1f}s: {text!r}")
except Exception as exc:
    print(f"FAILED after {time.time() - t:.1f}s: {exc}")
