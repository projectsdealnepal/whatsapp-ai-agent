"""The Gemini adapter: tool calls out, tool results back, thought signatures kept."""

import json

import httpx

from wa_agent.agent import Agent
from wa_agent.config import Settings
from wa_agent.llm import GeminiClient, make_client


def test_gemini_tool_loop_round_trip(make_env):
    svc, *_ = make_env(script={})
    svc.store.upsert_contact("447700900777", "Sam", inbound=True)
    svc.store.add_message("447700900777", "in", "customer", "Any 2-bed flats in Ancoats under 1400?", "wamid.g1")

    requests = []
    replies = iter([
        {"candidates": [{"content": {"role": "model", "parts": [
            {"thought": True, "text": "thinking..."},
            {"functionCall": {"name": "search_listings", "args": {"area": "Ancoats", "bedrooms": 2, "max_rent": 1400}},
             "thoughtSignature": "SIG123"},
        ]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [
            {"text": "Yes! Cotton Mill Lofts is £1,350 and Murrays' Yard is £1,395."},
        ]}}]},
    ])

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=next(replies))

    gem = GeminiClient("key", "gemini-test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    agent = Agent(gem, "ignored", svc.business, svc.store, svc.tools, svc.settings.now)
    reply = agent.reply("447700900777")

    assert reply.text.startswith("Yes! Cotton Mill Lofts")
    assert [c["name"] for c in reply.tool_calls] == ["search_listings"]
    assert "thinking" not in reply.text

    first, second = requests
    assert first["systemInstruction"]["parts"][0]["text"].startswith("You are the WhatsApp assistant")
    names = [f["name"] for f in first["tools"][0]["functionDeclarations"]]
    assert "book_viewing" in names and "handoff_to_human" in names

    model_turn, tool_turn = second["contents"][-2:]
    assert model_turn["role"] == "model"
    assert model_turn["parts"][0]["thoughtSignature"] == "SIG123"  # sent back unchanged
    response = tool_turn["parts"][0]["functionResponse"]
    assert response["name"] == "search_listings"
    assert [x["id"] for x in response["response"]["listings"]] == ["HL-101", "HL-102"]


def test_gemini_error_is_reported():
    def handler(request):
        return httpx.Response(403, json={"error": {"message": "key not valid"}})

    gem = GeminiClient("key", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        gem.messages.create(system="s", tools=[], messages=[{"role": "user", "content": "hi"}])
    except RuntimeError as exc:
        assert "403" in str(exc)
    else:
        raise AssertionError("expected an error")


def test_provider_choice():
    assert Settings(gemini_api_key="g").resolved_provider() == "gemini"
    assert Settings(anthropic_api_key="a", gemini_api_key="g").resolved_provider() == "anthropic"
    assert Settings(anthropic_api_key="a", gemini_api_key="g", llm_provider="gemini").resolved_provider() == "gemini"
    assert Settings().resolved_provider() is None
    assert isinstance(make_client(Settings(gemini_api_key="g")), GeminiClient)
    assert Settings(gemini_api_key="g", gemini_model="gemini-x").model_label == "gemini-x"
