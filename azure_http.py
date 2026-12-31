"""Small async Azure OpenAI client built directly on httpx.

It replaces the `openai` package, whose import took 4-5 s on its own and 6-18 s
during real runs on our laptop, mostly to load unused type definitions. Only
the two endpoints the agent needs are covered, with the SDK's call shape:

    client.responses.create(**body)          Foundry / v1 endpoint
    client.chat.completions.create(**body)   classic Azure resource (or v1)

Replies are plain attribute objects (`resp.usage.input_tokens`). With
`stream=True` the call returns an async iterator of events.
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
from types import SimpleNamespace
from typing import Any, AsyncGenerator, Optional

# httpx also loads its command-line tool (click, rich, pygments) if it can,
# which more than doubles its import time. It has a supported fallback for when
# that part is missing, so report it missing during this one import.
_skip_cli = "httpx" not in sys.modules and "httpx._main" not in sys.modules
if _skip_cli:
    sys.modules["httpx._main"] = None  # type: ignore[assignment]
try:
    import httpx
finally:
    if _skip_cli:
        sys.modules.pop("httpx._main", None)

MAX_RETRIES = 2
RETRY_STATUSES = frozenset({408, 409, 429})   # plus every 5xx
MAX_RETRY_DELAY = 8.0
MAX_RETRY_AFTER = 60.0
# Steps can be further apart than httpx's 5 s default, which would drop the
# connection and pay for a new TLS handshake.
KEEPALIVE_S = 90.0


def _system_tls() -> Any:
    """Checks server certificates against the certificates Windows trusts.

    httpx would load its own list instead, which takes about a second on our
    laptop against 0.3 s for this one. If Windows lacks a certificate the
    service needs, the client falls back to httpx's list (see `_post`).
    """
    import ssl

    return ssl.create_default_context()


class AzureAPIError(RuntimeError):
    """The service refused the request, or a stream reported an error."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _to_object(text: str) -> Any:
    return json.loads(text, object_hook=lambda d: SimpleNamespace(**d))


def _retry_delay(attempt: int, response: Optional[httpx.Response]) -> float:
    """Seconds before the next attempt; the server's own hint wins."""
    if response is not None:
        for header, scale in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
            try:
                hint = float(response.headers.get(header, "")) / scale
            except ValueError:
                continue
            if 0 < hint <= MAX_RETRY_AFTER:
                return hint
    delay = min(MAX_RETRY_DELAY, 0.5 * 2 ** attempt)
    return delay * (1.0 - 0.25 * random.random())


def _output_text(resp: Any) -> str:
    """Join the answer text of a Responses reply, skipping reasoning items."""
    return "".join(
        getattr(part, "text", "") or ""
        for item in getattr(resp, "output", None) or []
        if getattr(item, "type", "") == "message"
        for part in getattr(item, "content", None) or []
        if getattr(part, "type", "") == "output_text"
    )


async def _events(response: httpx.Response) -> AsyncGenerator[Any, None]:
    """Yield the JSON payload of each server-sent event."""
    try:
        data: list[str] = []
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
                continue
            if line or not data:
                continue   # other fields, or a blank line with no data
            payload, data = "\n".join(data), []
            if payload.strip() == "[DONE]":
                return
            event = _to_object(payload)
            if getattr(event, "error", None) or getattr(event, "type", "") == "error":
                raise AzureAPIError(f"stream error: {payload[:500]}")
            yield event
    finally:
        await response.aclose()


class AzureClient:
    """One connection pool for one Azure resource."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        api_version: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        """`api_version` selects the classic, per-deployment URL layout."""
        self._base = base_url.rstrip("/")
        self._api_version = api_version
        self._key, self._transport = api_key, transport
        self._own_tls = transport is None and sys.platform == "win32"
        self.http = self._new_http(_system_tls() if self._own_tls else True)
        self.responses = SimpleNamespace(create=self._create_response)
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_chat)
        )

    def _new_http(self, verify: Any) -> httpx.AsyncClient:
        # Redirects stay off: httpx would forward the api-key header to
        # whatever host a redirect names.
        return httpx.AsyncClient(
            headers={"api-key": self._key},
            timeout=httpx.Timeout(600.0, connect=10.0),
            limits=httpx.Limits(keepalive_expiry=KEEPALIVE_S),
            follow_redirects=False,
            transport=self._transport,
            verify=verify,
        )

    async def _use_httpx_certificates(self) -> None:
        """Windows did not know the certificate; httpx's own list may."""
        self._own_tls = False
        old, self.http = self.http, self._new_http(True)
        await old.aclose()

    async def aclose(self) -> None:
        await self.http.aclose()

    async def _create_response(self, **body: Any) -> Any:
        result = await self._post(f"{self._base}/responses", body)
        if not body.get("stream"):
            result.output_text = _output_text(result)
        return result

    async def _create_chat(self, **body: Any) -> Any:
        url = f"{self._base}/chat/completions"
        if self._api_version:
            url = (
                f"{self._base}/openai/deployments/{body['model']}"
                f"/chat/completions?api-version={self._api_version}"
            )
        return await self._post(url, body)

    async def _post(self, url: str, body: dict[str, Any]) -> Any:
        """POST with bounded retries for connection errors, 429 and 5xx."""
        stream = bool(body.get("stream"))
        for attempt in range(MAX_RETRIES + 1):
            last = attempt == MAX_RETRIES
            response: Optional[httpx.Response] = None
            try:
                request = self.http.build_request("POST", url, json=body)
                response = await self.http.send(request, stream=stream)
            except httpx.TransportError as e:
                if self._own_tls and "CERTIFICATE_VERIFY_FAILED" in str(e):
                    await self._use_httpx_certificates()
                    if not last:
                        continue   # at once, with the other list
                if last:
                    raise
            else:
                if response.is_success:
                    if stream:
                        return _events(response)
                    return _to_object(response.text)
                status = response.status_code
                if last or not (status in RETRY_STATUSES or status >= 500):
                    try:
                        detail = (await response.aread()).decode("utf-8", "replace")
                    finally:
                        await response.aclose()
                    raise AzureAPIError(
                        f"Error code: {status} - {detail[:1000]}", status
                    )
                await response.aclose()
            await asyncio.sleep(_retry_delay(attempt, response))
        raise AssertionError("unreachable")
