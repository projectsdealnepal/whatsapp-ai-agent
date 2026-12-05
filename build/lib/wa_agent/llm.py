"""Model clients.

- `anthropic.Anthropic`: the real thing.
- `RecordingClient`: wraps the real client and saves each model turn to a JSON script.
- `ScriptedClient`: replays a saved script, so tests and demos run with no API key.
  Tools, booking, CRM and the database all still run for real; only Claude's words are replayed.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace


def block_to_dict(block) -> dict:
    if isinstance(block, dict):
        return block
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return {"type": block.type}


def _ns_response(turn: dict, counter: list[int]) -> SimpleNamespace:
    blocks = []
    for b in turn["content"]:
        if b["type"] == "tool_use":
            counter[0] += 1
            blocks.append(SimpleNamespace(type="tool_use", id=f"toolu_{counter[0]:04d}", name=b["name"], input=b.get("input", {})))
        else:
            blocks.append(SimpleNamespace(type="text", text=b["text"]))
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=None)


class ScriptedClient:
    """`script` maps a WhatsApp id to the list of model turns for that conversation, in order."""

    def __init__(self, script: dict[str, list[dict]]):
        self.script = script
        self.pos: dict[str, int] = {}
        self.current: str | None = None
        self._ids = [0]
        self._lock = threading.Lock()
        self.messages = SimpleNamespace(create=self._create)

    @classmethod
    def from_file(cls, path: str | Path) -> "ScriptedClient":
        return cls(json.loads(Path(path).read_text()))

    def begin(self, wa_id: str) -> None:
        self.current = wa_id

    def _create(self, **_kwargs):
        with self._lock:
            turns = self.script.get(self.current or "", [])
            i = self.pos.get(self.current, 0)
            if i >= len(turns):
                turn = {"content": [{"type": "text", "text": "Thanks! A member of the team will follow up shortly."}]}
            else:
                turn = turns[i]
            self.pos[self.current] = i + 1
            return _ns_response(turn, self._ids)


class RecordingClient:
    """Calls Claude and appends every model turn to `path`, keyed by WhatsApp id."""

    def __init__(self, inner, path: str | Path):
        self.inner = inner
        self.path = Path(path)
        self.current: str | None = None
        self.messages = SimpleNamespace(create=self._create)

    def begin(self, wa_id: str) -> None:
        self.current = wa_id

    def _create(self, **kwargs):
        response = self.inner.messages.create(**kwargs)
        data = json.loads(self.path.read_text()) if self.path.exists() else {}
        turn = {"content": [{k: v for k, v in block_to_dict(b).items() if k != "id"} for b in response.content]}
        data.setdefault(self.current or "unknown", []).append(turn)
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        return response


def make_client(settings, record_to: str | None = None):
    if settings.script_file and not record_to:
        return ScriptedClient.from_file(settings.script_file)
    if not settings.anthropic_api_key:
        raise RuntimeError("Set ANTHROPIC_API_KEY, or SCRIPT_FILE to replay a recorded conversation.")
    import anthropic

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    return RecordingClient(client, record_to) if record_to else client
