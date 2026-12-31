"""Direct Azure client tests. A fake transport replaces the network."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

import agent
import azure_http
from azure_http import AzureAPIError, AzureClient

ROOT = Path(__file__).resolve().parents[1]
REPLY = {
    "output": [
        {"type": "reasoning", "content": [
            {"type": "reasoning_text", "text": "hidden"}]},
        {"type": "message", "content": [
            {"type": "output_text", "text": '{"action":'},
            {"type": "output_text", "text": '"done"}'}]},
    ],
    "usage": {
        "input_tokens": 100, "output_tokens": 5, "total_tokens": 105,
        "input_tokens_details": {"cached_tokens": 64},
        "output_tokens_details": {"reasoning_tokens": 2},
    },
}


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch):
    monkeypatch.setattr(azure_http, "_retry_delay", lambda attempt, resp: 0.0)


def _client(handler, **kw):
    return AzureClient(
        "https://res.example/openai/v1/", "test-key",
        transport=httpx.MockTransport(handler), **kw,
    )


def _sse(*events, done=True):
    text = "".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events)
    return text + ("data: [DONE]\n\n" if done else "")


def test_responses_request_and_reply():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=REPLY)

    resp = asyncio.run(
        _client(handler).responses.create(model="m", input="hi", store=False)
    )
    assert str(seen[0].url) == "https://res.example/openai/v1/responses"
    assert seen[0].headers["api-key"] == "test-key"
    assert json.loads(seen[0].content) == {
        "model": "m", "input": "hi", "store": False,
    }
    assert agent._extract_responses_text(resp) == '{"action":"done"}'
    assert agent._extract_token_usage(resp, "azure") == {
        "input_tokens": 100, "output_tokens": 5, "total_tokens": 105,
        "cached_input_tokens": 64, "reasoning_tokens": 2,
    }


def test_classic_resource_uses_deployment_url():
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}}]}
        )

    client = AzureClient(
        "https://res.openai.azure.com/", "k", api_version="2025-04-01-preview",
        transport=httpx.MockTransport(handler),
    )
    resp = asyncio.run(client.chat.completions.create(model="dep", messages=[]))
    assert resp.choices[0].message.content == "ok"
    assert urls == [
        "https://res.openai.azure.com/openai/deployments/dep"
        "/chat/completions?api-version=2025-04-01-preview"
    ]


@pytest.mark.parametrize("first", [429, 500, 503, "connect"])
def test_temporary_failures_are_retried(first):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            if first == "connect":
                raise httpx.ConnectError("down")
            return httpx.Response(first, json={"error": {"message": "busy"}})
        return httpx.Response(200, json=REPLY)

    asyncio.run(_client(handler).responses.create(model="m"))
    assert len(calls) == 2


@pytest.mark.parametrize(
    "status,attempts", [(400, 1), (401, 1), (307, 1), (503, 3)]
)
def test_errors_carry_the_reason_and_never_the_key(status, attempts):
    calls = []

    def handler(request):
        calls.append(str(request.url.host))
        return httpx.Response(
            status, headers={"location": "https://other.example/"},
            json={"error": {"message": "reasoning.effort is not supported"}},
        )

    with pytest.raises(AzureAPIError) as err:
        asyncio.run(_client(handler).responses.create(model="m"))
    assert err.value.status == status
    assert "reasoning.effort" in str(err.value)
    assert "test-key" not in str(err.value)
    # A redirect is reported, not followed with the key attached.
    assert calls == ["res.example"] * attempts


def test_retry_delay_honours_the_server_hint(monkeypatch):
    monkeypatch.undo()
    hint = httpx.Response(429, headers={"retry-after": "7"})
    assert azure_http._retry_delay(0, hint) == 7.0
    absurd = httpx.Response(429, headers={"retry-after": "9999"})
    assert azure_http._retry_delay(0, absurd) <= 0.5
    assert azure_http._retry_delay(9, None) <= azure_http.MAX_RETRY_DELAY


def test_streaming_events_and_stream_errors():
    async def collect(body):
        client = _client(lambda r: httpx.Response(200, text=body))
        stream = await client.responses.create(model="m", stream=True)
        return [e async for e in stream]

    events = asyncio.run(collect(_sse(
        {"type": "response.output_text.delta", "delta": "a"},
        {"type": "response.output_text.delta", "delta": "b\n"},
    )))
    assert "".join(e.delta for e in events) == "ab\n"
    with pytest.raises(AzureAPIError, match="overloaded"):
        asyncio.run(collect(_sse({"type": "error", "message": "overloaded"})))


def test_cancelling_a_call_stops_it_promptly():
    async def slow(request):
        await asyncio.sleep(30)

    async def run():
        task = asyncio.create_task(_client(slow).responses.create(model="m"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1.0)

    asyncio.run(run())


def _use_client(monkeypatch, handler, style="v1"):
    client = _client(
        handler, api_version="v" if style == "classic" else None
    )
    monkeypatch.setattr(agent, "_get_azure_client", lambda: (client, style))
    monkeypatch.setattr(agent, "AZURE_OPENAI_ENDPOINT", "https://res.example")
    monkeypatch.setattr(agent, "AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(agent, "AZURE_OPENAI_DEPLOYMENT", "gpt-6-luna")


def test_agent_drops_reasoning_when_the_model_rejects_it(monkeypatch):
    monkeypatch.setattr(agent, "AZURE_REASONING_EFFORT", "low")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if "reasoning" in bodies[-1]:
            return httpx.Response(
                400, json={"error": {"message": "reasoning not supported"}}
            )
        return httpx.Response(200, json=REPLY)

    _use_client(monkeypatch, handler)
    parsed, _ = asyncio.run(agent._call_model_json(
        "azure", "p", b"jpeg", {"type": "object"}, "s", 50, 5.0,
    ))
    assert parsed == {"action": "done"}
    assert ["reasoning" in b for b in bodies] == [True, False]


@pytest.mark.parametrize("style", ["v1", "classic"])
def test_legacy_streaming_path_uses_the_client(monkeypatch, style):
    parts = ['{"action": "click",', ' "target": "OK"}']
    events = (
        [{"type": "response.output_text.delta", "delta": p} for p in parts]
        if style == "v1" else
        [{"choices": []}]
        + [{"choices": [{"delta": {"content": p}}]} for p in parts]
    )
    _use_client(
        monkeypatch, lambda r: httpx.Response(200, text=_sse(*events)), style
    )
    monkeypatch.setattr(agent, "_ui_snapshot", lambda limit: [])

    async def run():
        frame = agent.Frame(seq=1, ts=0.0, data=b"jpeg")
        intent = agent.Intent(seq=1, ts=0.0, text="click ok")
        return [c async for c in agent.model_stream_azure(frame, intent)]

    out = asyncio.run(run())
    assert out[0]["complete"] == {"action": "click", "target": "OK"}


def test_slow_unused_packages_are_never_loaded():
    code = (
        "import sys, agent; agent.AZURE_OPENAI_ENDPOINT='https://r.example';"
        "agent.AZURE_OPENAI_API_KEY='k'; agent._get_azure_client();"
        "sys.exit(any(m in sys.modules for m in ('openai', 'rich', 'httpx._main')))"
    )
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0


def test_a_certificate_windows_does_not_know_falls_back_to_httpx(monkeypatch):
    """The faster certificate list must never cost a working connection."""
    seen = []

    class Client:
        def __init__(self, **kw):
            self.verify = kw["verify"]
            seen.append(self.verify)

        def build_request(self, method, url, json):
            return httpx.Request(method, url, json=json)

        async def send(self, request, stream=False):
            if self.verify is not True:
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] x")
            return httpx.Response(200, json={"ok": 1}, request=request)

        async def aclose(self):
            seen.append("closed")

    monkeypatch.setattr(azure_http.httpx, "AsyncClient", Client)
    monkeypatch.setattr(azure_http, "_system_tls", lambda: "windows list")
    monkeypatch.setattr(azure_http.sys, "platform", "win32")

    async def main():
        client = azure_http.AzureClient("https://x.test/openai/v1", "k")
        reply = await client._post("https://x.test/openai/v1/responses", {})
        return reply.ok

    assert asyncio.run(main()) == 1
    assert seen == ["windows list", True, "closed"]
