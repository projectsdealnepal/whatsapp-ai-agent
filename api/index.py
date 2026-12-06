"""Vercel entry point: every request is routed here (see vercel.json)."""

from wa_agent.app import create_app

app = create_app()
