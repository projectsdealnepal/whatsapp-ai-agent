"""Talk to the agent in your terminal, using your real Claude key.

    python scripts/chat.py                       # chat as a test customer
    python scripts/chat.py --record my_run.json  # also save Claude's turns for replay

Uses the same tools, database and CRM settings as the server. Nothing is sent on WhatsApp.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wa_agent.config import load_settings  # noqa: E402
from wa_agent.llm import make_client  # noqa: E402
from wa_agent.service import Service  # noqa: E402
from wa_agent.whatsapp import Inbound, Sender  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--wa-id", default="447700900999")
    p.add_argument("--name", default="Test Customer")
    p.add_argument("--record", help="save Claude's turns to this JSON file")
    args = p.parse_args()

    settings = load_settings()
    settings.script_file = ""
    svc = Service(settings, client=make_client(settings, record_to=args.record), sender=Sender())
    print(f"Chatting with the {svc.business.name} agent. Ctrl+C to stop.\n")
    while True:
        try:
            text = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        reply = svc.handle_inbound(Inbound(args.wa_id, f"cli.{time.time_ns()}", text, args.name))
        contact = svc.store.contact(args.wa_id)
        if reply:
            print(f"\nagent > {reply}\n")
        else:
            print("\n(agent is quiet: a person owns this chat)\n")
        print(f"        [lead: {contact['lead_status']} {contact['lead']}]\n")


if __name__ == "__main__":
    main()
