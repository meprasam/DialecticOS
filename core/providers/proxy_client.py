"""Hosted Backend Proxy SSE client (`/v1/chat/stream`).

Recommended default for Play Store production so upstream LLM API keys never ship inside
the Android `.aab` binary.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from core.providers.base import ChatTurnRequest, ProviderError, StreamEvent
from core.secrets import redact_secrets


async def stream_from_hosted_proxy(
    request: ChatTurnRequest,
    *,
    proxy_url: str,
    auth_token: str | None = None,
    cancel_event: asyncio.Event | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 35.0,
) -> AsyncIterator[StreamEvent]:
    """Stream typed SSE events from `POST {proxy_url}/v1/chat/stream`."""
    endpoint = f"{proxy_url.rstrip('/')}/v1/chat/stream"
    headers = {
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "X-Idempotency-Key": request.request_id,
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token.strip()}"

    payload: dict[str, Any] = {
        "request_id": request.request_id,
        "mode": request.mode,
        "temperature": 0.0 if request.mode != "standard" else 0.2,
        "seed": request.seed,
        "messages": request.messages or [{"role": "user", "content": request.user_prompt}],
        "memory_context": request.memory_context,
        "attachments": [
            {
                "kind": a.get("kind", "text"),
                "name": a.get("file_name", ""),
                "mime_type": a.get("mime_type", "text/plain"),
                "extracted_text": a.get("extracted_text", ""),
                "base64_data": a.get("base64_data", ""),
            }
            for a in request.attachments
        ],
        "include_audit": request.include_audit and request.mode != "standard",
        "energy_guardrail_active": bool(request.guardrail and request.guardrail.triggered),
    }

    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout_s) as client:
            async with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                if resp.status_code == 429:
                    retry_hdr = resp.headers.get("Retry-After")
                    retry_s = float(retry_hdr) if (retry_hdr and retry_hdr.isdigit()) else 1.0
                    raise ProviderError(
                        "RATE_LIMITED",
                        "Hosted proxy rate limit reached.",
                        http_status=429,
                        retryable=True,
                        retry_after_s=retry_s,
                    )
                if resp.status_code == 402:
                    raise ProviderError(
                        "QUOTA_EXCEEDED",
                        "Hosted daily quota reached. Switch to BYOK/Ollama or upgrade to Pro.",
                        http_status=402,
                        retryable=False,
                    )
                if resp.status_code in (401, 403):
                    raise ProviderError(
                        "AUTH_INVALID",
                        "Hosted proxy authentication failed.",
                        http_status=resp.status_code,
                        retryable=False,
                    )
                if resp.status_code >= 500:
                    raise ProviderError(
                        "UPSTREAM_UNAVAILABLE",
                        f"Hosted proxy returned HTTP {resp.status_code}.",
                        http_status=resp.status_code,
                        retryable=True,
                    )
                if resp.status_code >= 400:
                    body_err = (await resp.aread()).decode("utf-8", errors="replace")
                    raise ProviderError(
                        "BAD_REQUEST",
                        redact_secrets(body_err[:240]) or f"HTTP {resp.status_code}",
                        http_status=resp.status_code,
                        retryable=False,
                    )

                current_event = "message"
                data_lines: list[str] = []
                async for raw_line in resp.aiter_lines():
                    if cancel_event is not None and cancel_event.is_set():
                        yield StreamEvent("done", {"finish_reason": "cancelled"})
                        return
                    line = raw_line.strip("\r")
                    if not line:
                        if data_lines:
                            joined = "\n".join(data_lines)
                            data_lines.clear()
                            try:
                                parsed = json.loads(joined)
                            except json.JSONDecodeError:
                                parsed = {"text": joined}
                            yield StreamEvent(current_event, parsed)
                            if current_event == "done":
                                return
                        current_event = "message"
                        continue
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
    except ProviderError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderError(
            "UPSTREAM_TIMEOUT",
            f"Hosted proxy timed out ({redact_secrets(str(exc))}).",
            retryable=True,
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            "UPSTREAM_UNREACHABLE",
            f"Hosted proxy unreachable ({redact_secrets(str(exc))}).",
            retryable=True,
        ) from exc
