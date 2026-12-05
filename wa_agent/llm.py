"""Model clients. The agent talks to every model through one interface (Anthropic's
`messages.create`), so swapping providers changes nothing else.

- `anthropic.Anthropic`: Claude.
- `GeminiClient`: Google Gemini, translated to and from that interface.
- `RecordingClient`: wraps the real client and saves each model turn to a JSON script.
- `ScriptedClient`: replays a saved script, so tests and demos run with no API key.
  Tools, booking, CRM and the database all still run for real; only Claude's words are replayed.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx


def block_to_dict(block) -> dict:
    if isinstance(block, dict):
        return block
    raw = getattr(block, "raw", None)  # Gemini's original part (keeps its thought signature)
    if block.type == "text":
        out = {"type": "text", "text": block.text}
    elif block.type == "tool_use":
        out = {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    else:
        out = {"type": block.type}
    if raw is not None:
        out["raw"] = raw
    return out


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
        turn = {"content": [{k: v for k, v in block_to_dict(b).items() if k not in ("id", "raw")} for b in response.content]}
        data.setdefault(self.current or "unknown", []).append(turn)
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        return response


class GeminiClient:
    """Google Gemini behind the same `messages.create(...)` call the agent uses for Claude."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None,
                 thinking: str = "low", timeout: float = 120):
        self.model = model
        self.thinking = thinking  # Gemini 3+: "minimal", "low", "medium" or "high"; "" to leave it to the model
        self.http = client or httpx.Client(
            timeout=httpx.Timeout(timeout, connect=15), headers={"x-goog-api-key": api_key}
        )
        self._ids = 0
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, *, system: str, tools: list[dict], messages: list[dict], max_tokens: int = 1024, **_):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": self._contents(messages),
            "tools": [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in tools
            ]}] if tools else [],
            # room for the model's thinking as well as the reply
            "generationConfig": {"maxOutputTokens": max(max_tokens, 4096)},
        }
        if self.thinking and not self.model.startswith(("gemini-1", "gemini-2")):
            # a chat reply needs little reasoning; low thinking keeps replies fast
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": self.thinking}
        r = self._post(body)
        if r.status_code == 400 and "thinking" in r.text.lower() and "thinkingConfig" in body["generationConfig"]:
            body["generationConfig"].pop("thinkingConfig")  # model doesn't take this setting
            r = self._post(body)
        if r.status_code >= 400:
            raise RuntimeError(f"Gemini API {r.status_code}: {r.text[:500]}")
        data = r.json()
        candidates = data.get("candidates") or []
        if not candidates:
            reason = data.get("promptFeedback", {}).get("blockReason", "no candidates")
            raise RuntimeError(f"Gemini returned no answer ({reason})")
        blocks = []
        for part in candidates[0].get("content", {}).get("parts", []):
            if part.get("thought"):
                continue  # the model's private reasoning, not part of the reply
            if "functionCall" in part:
                self._ids += 1
                call = part["functionCall"]
                blocks.append(SimpleNamespace(type="tool_use", id=f"gem_{self._ids:05d}", name=call["name"],
                                              input=call.get("args") or {}, raw=part))
            elif part.get("text"):
                blocks.append(SimpleNamespace(type="text", text=part["text"], raw=part))
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=data.get("usageMetadata"))

    def _post(self, body: dict) -> httpx.Response:
        url = self.URL.format(model=self.model)
        for attempt in range(3):
            try:
                r = self.http.post(url, json=body)
            except httpx.TimeoutException:
                if attempt == 2:
                    raise RuntimeError(f"Gemini did not answer within {self.http.timeout.read:.0f}s (3 tries)")
                continue
            if r.status_code in (429, 500, 503) and attempt < 2:
                import re
                import time

                # Google says how long to wait ("retryDelay": "23s"); default to a short pause
                m = re.search(r'"retryDelay":\s*"(\d+)', r.text)
                time.sleep(min(int(m.group(1)) + 1, 60) if m else 3 * (attempt + 1))
                continue
            return r
        return r

    @staticmethod
    def _contents(messages: list[dict]) -> list[dict]:
        names: dict[str, str] = {}  # tool_use id -> function name, for the matching functionResponse
        out = []
        for m in messages:
            role = "user" if m["role"] == "user" else "model"
            content = m["content"]
            if isinstance(content, str):
                parts = [{"text": content}]
            else:
                parts = []
                for b in content:
                    if b["type"] == "text":
                        parts.append(b.get("raw") or {"text": b["text"]})
                    elif b["type"] == "tool_use":
                        names[b["id"]] = b["name"]
                        parts.append(b.get("raw") or {"functionCall": {"name": b["name"], "args": b["input"]}})
                    elif b["type"] == "tool_result":
                        try:
                            result = json.loads(b["content"])
                        except (TypeError, ValueError):
                            result = b["content"]
                        if not isinstance(result, dict):
                            result = {"result": result}
                        parts.append({"functionResponse": {"name": names.get(b["tool_use_id"], "tool"), "response": result}})
            if out and out[-1]["role"] == role:
                out[-1]["parts"].extend(parts)
            else:
                out.append({"role": role, "parts": parts})
        return out


def make_client(settings, record_to: str | None = None):
    """SCRIPT_FILE replays a recorded run. Otherwise LLM_PROVIDER picks the model: 'anthropic',
    'gemini', or 'auto' (Claude if an Anthropic key is set, else Gemini)."""
    if settings.script_file and not record_to:
        return ScriptedClient.from_file(settings.script_file)
    provider = settings.resolved_provider()
    if provider == "gemini":
        client = GeminiClient(settings.gemini_api_key, settings.gemini_model, thinking=settings.gemini_thinking)
    elif provider == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    else:
        raise RuntimeError("Set GEMINI_API_KEY or ANTHROPIC_API_KEY in .env (or SCRIPT_FILE to replay a recorded run).")
    return RecordingClient(client, record_to) if record_to else client
