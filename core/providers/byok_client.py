"""Direct BYOK (Bring Your Own Key) SSE streaming adapters for OpenAI, Anthropic, and Google Gemini.

Keys are read strictly in-memory from `SecureKeyStore` and never logged or written to SQLite.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from core.adversary import (
    PERSONA_SYSTEM_PROMPTS,
    RawCritique,
    build_offline_critique,
    compute_prompt_hash,
    compute_schema_hash,
)
from core.providers.base import ChatTurnRequest, ProviderError, StreamEvent, estimate_token_count
from core.secrets import redact_secrets

DEFAULT_BYOK_MODELS: dict[str, str] = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.5-flash",
}


def _build_system_instruction(request: ChatTurnRequest) -> str:
    base = PERSONA_SYSTEM_PROMPTS.get(request.mode, PERSONA_SYSTEM_PROMPTS["adversary"])
    parts = [base]
    if request.memory_context:
        mem_lines = "\n".join(f"- {m.get('claim_text', '')}" for m in request.memory_context[:5] if m.get("claim_text"))
        if mem_lines:
            parts.append(f"Workspace Memory Context:\n{mem_lines}")
    if request.guardrail and request.guardrail.triggered:
        parts.append(f"Operational Recovery Guardrail: {request.guardrail.operational_directive}")
    return "\n\n".join(parts)


async def stream_from_byok(
    request: ChatTurnRequest,
    *,
    provider: str,
    api_key: str,
    contradiction_detected: bool = False,
    contradiction_note: str = "",
    cancel_event: asyncio.Event | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 40.0,
) -> AsyncIterator[StreamEvent]:
    """Stream tokens directly from OpenAI, Anthropic, or Gemini using the user's OS-keystore API key."""
    norm = provider.strip().lower()
    if not api_key or not api_key.strip():
        raise ProviderError("AUTH_MISSING", f"No BYOK API key stored for {norm}.", retryable=False)

    model_id = (request.model_override or DEFAULT_BYOK_MODELS.get(norm, "gpt-4o-mini")).strip()
    sys_prompt = _build_system_instruction(request)
    p_hash = compute_prompt_hash(sys_prompt)
    s_hash = compute_schema_hash(RawCritique)
    temp = 0.0 if request.mode != "standard" else 0.2

    yield StreamEvent(
        "meta",
        {
            "request_id": request.request_id,
            "route": "byok",
            "provider": norm,
            "model_id": model_id,
            "prompt_hash": p_hash,
            "schema_hash": s_hash,
        },
    )

    user_content = request.user_prompt
    doc_snippets = [
        f"[Attachment {a.get('file_name', 'doc')}]:\n{a.get('extracted_text', '')[:6000]}"
        for a in request.attachments
        if a.get("extracted_text")
    ]
    if doc_snippets:
        user_content = "\n\n".join(doc_snippets) + "\n\n" + user_content

    history = [
        {"role": m.get("role", "user"), "content": str(m.get("content", ""))}
        for m in request.messages[:-1]
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()
    ][-10:]

    collected: list[str] = []
    seq = 0

    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout_s) as client:
            if norm == "openai":
                url = "https://api.openai.com/v1/chat/completions"
                headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}
                msgs = [{"role": "system", "content": sys_prompt}, *history, {"role": "user", "content": user_content}]
                body = {"model": model_id, "messages": msgs, "temperature": temp, "stream": True}
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    _check_byok_status(resp, norm)
                    async for raw_line in resp.aiter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            yield StreamEvent("done", {"finish_reason": "cancelled"})
                            return
                        if not raw_line.startswith("data:"):
                            continue
                        data_str = raw_line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        chunk = json.loads(data_str)
                        choices = chunk.get("choices") or []
                        if choices:
                            delta_txt = (choices[0].get("delta") or {}).get("content") or ""
                            if delta_txt:
                                seq += 1
                                collected.append(delta_txt)
                                yield StreamEvent("delta", {"seq": seq, "text": delta_txt})

            elif norm == "anthropic":
                url = "https://api.anthropic.com/v1/messages"
                headers = {
                    "x-api-key": api_key.strip(),
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                }
                msgs = [*history, {"role": "user", "content": user_content}]
                body = {
                    "model": model_id,
                    "system": sys_prompt,
                    "messages": msgs,
                    "max_tokens": 1536,
                    "temperature": temp,
                    "stream": True,
                }
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    _check_byok_status(resp, norm)
                    async for raw_line in resp.aiter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            yield StreamEvent("done", {"finish_reason": "cancelled"})
                            return
                        if not raw_line.startswith("data:"):
                            continue
                        chunk = json.loads(raw_line[5:].strip())
                        if chunk.get("type") == "content_block_delta":
                            delta_txt = (chunk.get("delta") or {}).get("text") or ""
                            if delta_txt:
                                seq += 1
                                collected.append(delta_txt)
                                yield StreamEvent("delta", {"seq": seq, "text": delta_txt})

            elif norm == "gemini":
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:streamGenerateContent?alt=sse"
                headers = {"x-goog-api-key": api_key.strip(), "Content-Type": "application/json"}
                contents = [
                    {
                        "role": "model" if m["role"] == "assistant" else "user",
                        "parts": [{"text": m["content"]}],
                    }
                    for m in [*history, {"role": "user", "content": user_content}]
                ]
                body = {
                    "systemInstruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "generationConfig": {"temperature": temp},
                }
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    _check_byok_status(resp, norm)
                    async for raw_line in resp.aiter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            yield StreamEvent("done", {"finish_reason": "cancelled"})
                            return
                        if not raw_line.startswith("data:"):
                            continue
                        chunk = json.loads(raw_line[5:].strip())
                        cands = chunk.get("candidates") or []
                        if cands:
                            parts = ((cands[0].get("content") or {}).get("parts")) or []
                            for p in parts:
                                delta_txt = p.get("text") or ""
                                if delta_txt:
                                    seq += 1
                                    collected.append(delta_txt)
                                    yield StreamEvent("delta", {"seq": seq, "text": delta_txt})
            else:
                raise ProviderError("UNSUPPORTED_PROVIDER", f"Unsupported BYOK provider: {norm!r}")

    except ProviderError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderError("UPSTREAM_TIMEOUT", f"{norm} request timed out.", retryable=True) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            "UPSTREAM_UNREACHABLE",
            f"{norm} connection error: {redact_secrets(str(exc))}",
            retryable=True,
        ) from exc

    if request.include_audit and request.mode != "standard":
        audit_obj = build_offline_critique(
            claim_text=request.user_prompt,
            context_domain=request.mode,
            contradiction_detected=contradiction_detected,
            contradiction_note=contradiction_note,
            guardrail=request.guardrail,
        )
        yield StreamEvent("audit", audit_obj.model_dump())

    full_text = "".join(collected)
    yield StreamEvent(
        "usage",
        {
            "prompt_tokens": estimate_token_count(sys_prompt + user_content),
            "completion_tokens": estimate_token_count(full_text),
        },
    )
    yield StreamEvent("done", {"finish_reason": "stop"})


def _check_byok_status(resp: httpx.Response, provider: str) -> None:
    if resp.status_code == 429:
        retry_hdr = resp.headers.get("Retry-After")
        retry_s = float(retry_hdr) if (retry_hdr and retry_hdr.isdigit()) else 1.0
        raise ProviderError(
            "RATE_LIMITED",
            f"{provider.title()} API rate limit (HTTP 429).",
            http_status=429,
            retryable=True,
            retry_after_s=retry_s,
        )
    if resp.status_code in (401, 403):
        raise ProviderError(
            "AUTH_INVALID",
            f"{provider.title()} BYOK key rejected (HTTP {resp.status_code}). Check Settings -> API Keys.",
            http_status=resp.status_code,
            retryable=False,
        )
    if resp.status_code >= 500:
        raise ProviderError(
            "UPSTREAM_UNAVAILABLE",
            f"{provider.title()} server error (HTTP {resp.status_code}).",
            http_status=resp.status_code,
            retryable=True,
        )
    if resp.status_code >= 400:
        raise ProviderError(
            "BAD_REQUEST",
            f"{provider.title()} rejected request (HTTP {resp.status_code}).",
            http_status=resp.status_code,
            retryable=False,
        )
