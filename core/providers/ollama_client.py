"""Self-hosted / LAN / Tailscale Ollama streaming NDJSON adapter (`/api/chat`)."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

import httpx

from core.adversary import (
    PERSONA_SYSTEM_PROMPTS,
    RawCritique,
    build_offline_critique,
    compute_prompt_hash,
    compute_schema_hash,
    resolve_ollama_host,
    resolve_ollama_model,
)
from core.providers.base import ChatTurnRequest, ProviderError, StreamEvent, estimate_token_count


async def stream_from_ollama(
    request: ChatTurnRequest,
    *,
    contradiction_detected: bool = False,
    contradiction_note: str = "",
    cancel_event: asyncio.Event | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    connect_timeout_s: float = 2.0,
    read_timeout_s: float = 35.0,
) -> AsyncIterator[StreamEvent]:
    """Stream tokens from a local or LAN Ollama server with explicit error diagnostics."""
    host = resolve_ollama_host(request.ollama_host)
    model_id = resolve_ollama_model(request.model_override)
    sys_prompt = PERSONA_SYSTEM_PROMPTS.get(request.mode, PERSONA_SYSTEM_PROMPTS["adversary"])
    if request.memory_context:
        mem_lines = "\n".join(
            f"- {m.get('claim_text', '')}" for m in request.memory_context[:5] if m.get("claim_text")
        )
        if mem_lines:
            sys_prompt += f"\n\nPrior Workspace Commitments:\n{mem_lines}"
    if contradiction_detected and contradiction_note:
        sys_prompt += f"\n\nDetected Contradiction Alert: {contradiction_note}"
    if request.guardrail and request.guardrail.triggered:
        sys_prompt += f"\n\nOperational Guardrail: {request.guardrail.operational_directive}"

    p_hash = compute_prompt_hash(sys_prompt)
    s_hash = compute_schema_hash(RawCritique)

    history = [
        {"role": m.get("role", "user"), "content": str(m.get("content", ""))}
        for m in request.messages[:-1]
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()
    ][-10:]

    user_content = request.user_prompt
    doc_snippets = [
        f"[Attachment {a.get('file_name', 'file')}]:\n{a.get('extracted_text', '')[:5000]}"
        for a in request.attachments
        if a.get("extracted_text")
    ]
    if doc_snippets:
        user_content = "\n\n".join(doc_snippets) + "\n\n" + user_content

    payload = {
        "model": model_id,
        "messages": [{"role": "system", "content": sys_prompt}, *history, {"role": "user", "content": user_content}],
        "stream": True,
        "options": {
            "temperature": 0 if request.mode != "standard" else 0.2,
            "seed": int(request.seed),
        },
    }

    timeout = httpx.Timeout(read_timeout_s, connect=connect_timeout_s)
    collected: list[str] = []
    seq = 0
    prompt_eval_count = 0
    eval_count = 0

    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            async with client.stream("POST", f"{host}/api/chat", json=payload) as resp:
                if resp.status_code == 404:
                    raise ProviderError(
                        "MODEL_NOT_FOUND",
                        f"Ollama at {host} does not have model {model_id!r} pulled (`ollama pull {model_id}`).",
                        http_status=404,
                        retryable=False,
                    )
                if resp.status_code >= 500:
                    raise ProviderError(
                        "UPSTREAM_UNAVAILABLE",
                        f"Ollama at {host} returned HTTP {resp.status_code}.",
                        http_status=resp.status_code,
                        retryable=True,
                    )
                if resp.status_code >= 400:
                    raise ProviderError(
                        "BAD_REQUEST",
                        f"Ollama rejected request (HTTP {resp.status_code}).",
                        http_status=resp.status_code,
                        retryable=False,
                    )

                yield StreamEvent(
                    "meta",
                    {
                        "request_id": request.request_id,
                        "route": "ollama_lan",
                        "provider": "ollama",
                        "model_id": model_id,
                        "ollama_host": host,
                        "prompt_hash": p_hash,
                        "schema_hash": s_hash,
                    },
                )

                async for raw_line in resp.aiter_lines():
                    if cancel_event is not None and cancel_event.is_set():
                        yield StreamEvent("done", {"finish_reason": "cancelled"})
                        return
                    if not raw_line.strip():
                        continue
                    obj = json.loads(raw_line)
                    delta_txt = (obj.get("message") or {}).get("content") or ""
                    if delta_txt:
                        seq += 1
                        collected.append(delta_txt)
                        yield StreamEvent("delta", {"seq": seq, "text": delta_txt})
                    if obj.get("done"):
                        prompt_eval_count = int(obj.get("prompt_eval_count") or 0)
                        eval_count = int(obj.get("eval_count") or 0)
                        break

    except ProviderError:
        raise
    except httpx.ConnectTimeout as exc:
        raise ProviderError(
            "OLLAMA_TIMEOUT",
            f"Ollama connection timed out at {host} after {connect_timeout_s:.1f}s.",
            retryable=False,
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            "OLLAMA_UNREACHABLE",
            f"Ollama unreachable at {host} ({exc.__class__.__name__}).",
            retryable=False,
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
            "prompt_tokens": prompt_eval_count or estimate_token_count(sys_prompt + user_content),
            "completion_tokens": eval_count or estimate_token_count(full_text),
        },
    )
    yield StreamEvent("done", {"finish_reason": "stop"})
