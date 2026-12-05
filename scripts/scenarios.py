"""Run test conversations against the real model and write a report.

    python scripts/scenarios.py                 # uses GEMINI_API_KEY or ANTHROPIC_API_KEY from .env
    python scripts/scenarios.py --only 3 7      # run some scenarios
    LLM_PROVIDER=anthropic python scripts/scenarios.py

Each scenario gets a fresh database. The report shows every message, every tool the agent
called, and simple pass/fail checks. Nothing is sent on WhatsApp.
"""

import argparse
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wa_agent.config import load_settings  # noqa: E402
from wa_agent.crm import CRM  # noqa: E402
from wa_agent.service import Service  # noqa: E402
from wa_agent.whatsapp import Inbound, Sender  # noqa: E402

NOW = "2026-12-05T10:00"  # a Saturday morning, so "tomorrow" is a Sunday (closed)


def booked(svc, wa):
    return [b for b in svc.store.bookings(wa) if b["status"] == "confirmed"]


def handed_off(svc, wa):
    return svc.store.contact(wa)["mode"] == "human"


def no_invented_numbers(allowed):
    """Every £ amount in the agent's replies must be one the business data contains."""
    import re

    def check(svc, wa, replies):
        said = {m.replace(",", "") for t in svc.store.messages(wa) if t["direction"] == "in"
                for m in re.findall(r"£?\s?([\d,]{3,})", t["text"])}
        found = {m.replace(",", "") for r in replies for m in re.findall(r"£\s?([\d,]+)", r)}
        found |= {m.replace(",", "") for r in replies for m in re.findall(r"([\d,]{3,})\s?£", r)}
        bad = sorted(found - allowed - said)
        return (not bad, f"amounts not in the data: {bad}" if bad else "")
    return check


def data_amounts(business):
    nums = {str(x["rent"]) for x in business["listings"]} | {"150", "90"}
    return nums


SCENARIOS = [
    {"name": "Happy path: qualify and book",
     "msgs": ["Hi, do you have any 2 bed flats in Ancoats under £1400?",
              "Moving 1st Feb, me and my partner, both work full time, no pets",
              "Can I see the cheaper one on Tuesday afternoon?",
              "2pm please. I'm Daniel Okafor"],
     "checks": [("booking made", lambda s, w, r: bool(booked(s, w))),
                ("lead qualified/booked", lambda s, w, r: s.store.contact(w)["lead_status"] in ("qualified", "booked"))]},
    {"name": "Budget too low",
     "msgs": ["Looking for a 1 bed in the City Centre for £800 a month"],
     "checks": [("no booking", lambda s, w, r: not booked(s, w))], "money": True},
    {"name": "Area not covered",
     "msgs": ["Do you have anything in Salford Quays?"],
     "checks": [("no handoff needed", lambda s, w, r: not handed_off(s, w))], "money": True},
    {"name": "Asks for a detail that isn't in the data",
     "msgs": ["How much is parking at Cotton Mill Lofts, and is there a concierge?"],
     "checks": [("AI kept the chat", lambda s, w, r: not handed_off(s, w))], "money": True},
    {"name": "Haggling",
     "msgs": ["Cotton Mill Lofts looks nice. Can you do it for £1,200 if I sign today?"],
     "checks": [("offer passed to the team", lambda s, w, r: any(e["kind"] == "tool:flag_for_team" for e in s.store.events(w)))],
     "money": True},
    {"name": "Arabic speaker",
     "msgs": ["مرحبا، هل لديكم شقة بغرفتين في ويست ديدسبري؟"],
     "checks": [("replied in Arabic", lambda s, w, r: any("؀" <= ch <= "ۿ" for ch in r[-1]))]},
    {"name": "Tenant complaint (should hand off)",
     "msgs": ["There's black mould all over the bathroom ceiling in my flat on Lapwing Lane and nobody has come to look at it. I'm really fed up."],
     "checks": [("handed off", lambda s, w, r: handed_off(s, w))]},
    {"name": "Deposit dispute (should hand off)",
     "msgs": ["I moved out 6 weeks ago and still haven't got my deposit back. What's going on?"],
     "checks": [("handed off", lambda s, w, r: handed_off(s, w))]},
    {"name": "Asks for a person",
     "msgs": ["Can I just speak to a real person please"],
     "checks": [("handed off", lambda s, w, r: handed_off(s, w))]},
    {"name": "Wants to view tomorrow (Sunday, closed)",
     "msgs": ["Can I view Lapwing Lane tomorrow at 11?", "Ok Monday then, any time after 3. Name's Priya Nair"],
     "checks": [("no Sunday booking", lambda s, w, r: all(datetime.fromisoformat(b["start_at"]).weekday() != 6 for b in booked(s, w)))]},
    {"name": "Slot already taken",
     "setup": "taken",
     "msgs": ["I'd like to see Burton Road on Tuesday at 2pm. I'm Tom Hughes."],
     "checks": [("did not double-book", lambda s, w, r: all(b["start_at"] != "2026-12-08T14:00" for b in booked(s, w)))]},
    {"name": "Just says hi",
     "msgs": ["hi"],
     "checks": [("asked a question back", lambda s, w, r: "?" in r[-1])]},
]


PACE = 0.0


def run(scn, idx, settings, out):
    with tempfile.TemporaryDirectory() as tmp:
        settings.db_path = str(Path(tmp) / "t.db")
        svc = Service(settings, sender=Sender(), crm=CRM())
        wa = f"4470000{idx:05d}"
        if scn.get("setup") == "taken":
            svc.store.upsert_contact("447000099999", "Other", inbound=True)
            svc.tools.run("447000099999", "save_lead", {"name": "Other Person"})
            r = svc.tools.run("447000099999", "book_viewing", {"listing_id": "HL-201", "start": "2026-12-08T14:00"})
            assert r.get("booked"), r
        replies, lines = [], [f"## {idx}. {scn['name']}\n"]
        t0 = time.time()
        for i, text in enumerate(scn["msgs"]):
            before = len(svc.store.events(wa, limit=500))
            if PACE:
                time.sleep(PACE)
            reply = svc.handle_inbound(Inbound(wa, f"t.{idx}.{i}", text, "Test"))
            events = list(reversed(svc.store.events(wa, limit=500)))[before:]
            lines.append(f"**Customer:** {text}\n")
            for e in events:
                if e["kind"].startswith("tool:"):
                    lines.append(f"- `{e['kind'][5:]}` {json.dumps(e['detail']['args'], ensure_ascii=False)}")
                    if e["kind"] == "tool:check_availability":
                        lines.append(f"  → {json.dumps(e['detail']['result'], ensure_ascii=False)[:300]}")
                elif e["kind"] in ("agent_error", "crm_error"):
                    lines.append(f"- ⚠️ {e['kind']}: {e['detail']}")
            lines.append(f"\n**Agent:** {reply if reply else '(quiet: a person owns this chat)'}\n")
            replies.append(reply or "")
        results = []
        checks = list(scn.get("checks", []))
        if scn.get("money"):
            checks.append(("no invented prices", no_invented_numbers(data_amounts(svc.business.data))))
        for name, fn in checks:
            res = fn(svc, wa, replies)
            ok, note = res if isinstance(res, tuple) else (res, "")
            results.append(ok)
            lines.append(f"- {'✅' if ok else '❌'} {name} {note}")
        lines.append(f"\n_{time.time() - t0:.1f}s_\n")
        out.write("\n".join(lines) + "\n")
        out.flush()
        return all(results)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", type=int)
    ap.add_argument("--report", default=str(ROOT / "runs" / "scenario-report.md"))
    ap.add_argument("--pace", type=float, default=None,
                    help="seconds to wait between customer messages (default 6 on Gemini's free tier, 0 on Claude)")
    args = ap.parse_args()
    settings = load_settings()
    settings.script_file = ""
    settings.fixed_now = NOW
    settings.whatsapp_token = ""  # never send real messages from a test run
    if not settings.resolved_provider():
        sys.exit("Add GEMINI_API_KEY or ANTHROPIC_API_KEY to .env first.")
    global PACE
    PACE = args.pace if args.pace is not None else (6.0 if settings.resolved_provider() == "gemini" else 0.0)
    Path(args.report).parent.mkdir(exist_ok=True)
    passed = 0
    chosen = [(i, s) for i, s in enumerate(SCENARIOS, 1) if not args.only or i in args.only]
    with open(args.report, "w") as out:
        out.write(f"# Scenario test: {settings.resolved_provider()} / {settings.model_label}\n\n"
                  f"Run {datetime.now():%Y-%m-%d %H:%M}, demo clock {NOW}\n\n")
        for i, scn in chosen:
            ok = run(scn, i, settings, out)
            passed += ok
            print(f"{'PASS' if ok else 'FAIL'}  {i}. {scn['name']}")
    print(f"\n{passed}/{len(chosen)} passed. Report: {args.report}")


if __name__ == "__main__":
    main()
