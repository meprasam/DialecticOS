"""Production multi-provider router with entitlement gating, retry backoff, and offline fallback.

Routing modes:
1. `hosted_proxy`: Play Store–safe backend proxy (API keys stay server-side; Free/Pro daily quota enforced).
2. `byok`: Direct OpenAI / Anthropic / Gemini SSE using keys from OS `SecureKeyStore`.
3. `ollama_lan`: Self-hosted / LAN / Tailscale Ollama `/api/chat` NDJSON stream.
4. `offline_fallback`: Deterministic zero-network anti-sycophancy conversational + audit engine.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import random
import re
import time
from typing import AsyncIterator, Sequence

import httpx

from core.adversary import (
    PERSONA_SYSTEM_PROMPTS,
    RawCritique,
    build_offline_conversational_turn,
    check_non_clinical_safety_boundary,
    compute_prompt_hash,
    compute_schema_hash,
)
from core.billing import evaluate_entitlement
from core.db import DEFAULT_DB_PATH, record_usage_ledger
from core.providers.base import ChatTurnRequest, ProviderError, StreamEvent, estimate_token_count
from core.providers.byok_client import stream_from_byok
from core.providers.ollama_client import stream_from_ollama
from core.providers.proxy_client import stream_from_hosted_proxy
from core.secrets import SecureKeyStore


class ProviderRouter:
    """Coordinates provider selection, quotas, retries with jitter, telemetry, and offline fallback."""

    def __init__(
        self,
        *,
        keystore: SecureKeyStore | None = None,
        db_path: str | Path = DEFAULT_DB_PATH,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 2,
        base_backoff_s: float = 0.25,
    ) -> None:
        self.keystore = keystore or SecureKeyStore()
        self.db_path = db_path
        self.transport = transport
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s

    def resolve_route(self, request: ChatTurnRequest) -> str:
        """Select concrete route (`hosted_proxy`, `byok`, `ollama_lan`, or `offline_fallback`)."""
        pref = (request.route_preference or "auto").strip().lower()
        if pref in ("hosted_proxy", "byok", "ollama_lan", "offline_fallback"):
            return pref

        # Auto priority: configured BYOK -> configured Hosted Proxy -> LAN Ollama (w/ offline fallback)
        if self.keystore.get_byok_key(request.byok_provider):
            return "byok"
        if request.proxy_url and request.proxy_url.strip():
            return "hosted_proxy"
        return "ollama_lan"

    async def stream_turn(
        self,
        request: ChatTurnRequest,
        *,
        prior_claims: Sequence[str] = (),
        contradiction_detected: bool = False,
        contradiction_note: str = "",
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Execute a full streaming turn with safety guardrails, retries, and usage ledger logging."""
        start_ns = time.perf_counter_ns()
        first_token_ms: float | None = None

        # 1. Pre-generation Non-Clinical & Crisis Safety Boundary
        safety_hit, safety_code, safety_md = check_non_clinical_safety_boundary(request.user_prompt)
        if safety_hit:
            yield StreamEvent(
                "meta",
                {
                    "request_id": request.request_id,
                    "route": "offline_fallback",
                    "provider": "safety_guardrail",
                    "model_id": "non-clinical-guardrail-v2",
                    "safety_code": safety_code,
                    "prompt_hash": compute_prompt_hash(safety_code),
                    "schema_hash": compute_schema_hash(RawCritique),
                },
            )
            yield StreamEvent("delta", {"seq": 1, "text": safety_md})
            yield StreamEvent("usage", {"prompt_tokens": 0, "completion_tokens": estimate_token_count(safety_md)})
            yield StreamEvent("done", {"finish_reason": "safety_boundary"})
            return

        route = self.resolve_route(request)
        has_multimodal = any(a.get("kind") in ("image", "pdf") for a in request.attachments)

        # 2. Entitlement & Daily Quota Check
        gate = evaluate_entitlement(
            route,
            has_hosted_vision_or_pdf=(route == "hosted_proxy" and has_multimodal),
            db_path=self.db_path,
        )
        if not gate.allowed:
            record_usage_ledger(
                route=route,
                provider="entitlement_gate",
                model_id="quota_gate",
                chat_id=request.chat_id,
                message_id=request.message_id,
                http_status=402,
                error_code=gate.error_code,
                db_path=self.db_path,
            )
            yield StreamEvent(
                "error",
                {
                    "code": gate.error_code,
                    "message": gate.reason,
                    "upgrade_recommended": gate.upgrade_recommended,
                    "used_today": gate.used_today,
                    "daily_limit": gate.daily_limit,
                },
            )
            yield StreamEvent("done", {"finish_reason": "quota_exceeded"})
            return

        # 3. Offline explicit route
        if route == "offline_fallback":
            async for ev in self._stream_offline_turn(
                request,
                prior_claims=prior_claims,
                fallback_reason="Offline local mode selected",
                start_ns=start_ns,
                cancel_event=cancel_event,
            ):
                yield ev
            return

        # 4. Networked route with exponential backoff + full jitter on retryable errors
        attempt = 0
        last_error: ProviderError | None = None
        prompt_toks = 0
        comp_toks = 0
        used_provider = route
        used_model = request.model_override or "default"

        while attempt <= self.max_retries:
            if cancel_event is not None and cancel_event.is_set():
                yield StreamEvent("done", {"finish_reason": "cancelled"})
                return

            emitted_delta = False
            try:
                stream = self._open_route_stream(
                    route,
                    request,
                    contradiction_detected=contradiction_detected,
                    contradiction_note=contradiction_note,
                    cancel_event=cancel_event,
                )
                async for ev in stream:
                    if ev.event == "meta":
                        used_provider = str(ev.data.get("provider", route))
                        used_model = str(ev.data.get("model_id", used_model))
                    elif ev.event == "delta":
                        emitted_delta = True
                        if first_token_ms is None:
                            first_token_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
                    elif ev.event == "usage":
                        prompt_toks = int(ev.data.get("prompt_tokens", 0))
                        comp_toks = int(ev.data.get("completion_tokens", 0))
                    yield ev

                total_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
                record_usage_ledger(
                    route=route,
                    provider=used_provider,
                    model_id=used_model,
                    chat_id=request.chat_id,
                    message_id=request.message_id,
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                    ttft_ms=first_token_ms,
                    latency_ms=total_ms,
                    http_status=200,
                    retry_count=attempt,
                    db_path=self.db_path,
                )
                return

            except ProviderError as exc:
                last_error = exc
                if exc.retryable and not emitted_delta and attempt < self.max_retries:
                    delay = exc.retry_after_s or (
                        self.base_backoff_s * (2**attempt) + random.uniform(0.01, 0.12)
                    )
                    attempt += 1
                    await asyncio.sleep(min(delay, 3.0))
                    continue
                break

        # 5. Graceful fallback or terminal error reporting
        assert last_error is not None
        if request.allow_offline_fallback and route == "ollama_lan":
            async for ev in self._stream_offline_turn(
                request,
                prior_claims=prior_claims,
                fallback_reason=last_error.message,
                start_ns=start_ns,
                cancel_event=cancel_event,
            ):
                yield ev
            return

        total_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
        record_usage_ledger(
            route=route,
            provider=used_provider,
            model_id=used_model,
            chat_id=request.chat_id,
            message_id=request.message_id,
            latency_ms=total_ms,
            http_status=last_error.http_status or 503,
            retry_count=attempt,
            error_code=last_error.code,
            db_path=self.db_path,
        )
        yield StreamEvent(
            "error",
            {
                "code": last_error.code,
                "message": last_error.message,
                "http_status": last_error.http_status,
            },
        )
        yield StreamEvent("done", {"finish_reason": "error"})

    def _open_route_stream(
        self,
        route: str,
        request: ChatTurnRequest,
        *,
        contradiction_detected: bool,
        contradiction_note: str,
        cancel_event: asyncio.Event | None,
    ) -> AsyncIterator[StreamEvent]:
        if route == "hosted_proxy":
            if not request.proxy_url:
                raise ProviderError(
                    "PROXY_UNCONFIGURED",
                    "Hosted proxy URL is not configured yet. Configure Proxy URL, add a BYOK key, or use Ollama.",
                    retryable=False,
                )
            return stream_from_hosted_proxy(
                request,
                proxy_url=request.proxy_url,
                auth_token=self.keystore.get_proxy_token(),
                cancel_event=cancel_event,
                transport=self.transport,
            )
        if route == "byok":
            key = self.keystore.get_byok_key(request.byok_provider)
            if not key:
                raise ProviderError(
                    "AUTH_MISSING",
                    f"No BYOK API key saved for {request.byok_provider.title()}. Add it in Settings -> Routing & Keys.",
                    retryable=False,
                )
            return stream_from_byok(
                request,
                provider=request.byok_provider,
                api_key=key,
                contradiction_detected=contradiction_detected,
                contradiction_note=contradiction_note,
                cancel_event=cancel_event,
                transport=self.transport,
            )
        return stream_from_ollama(
            request,
            contradiction_detected=contradiction_detected,
            contradiction_note=contradiction_note,
            cancel_event=cancel_event,
            transport=self.transport,
        )

    async def _stream_offline_turn(
        self,
        request: ChatTurnRequest,
        *,
        prior_claims: Sequence[str],
        fallback_reason: str,
        start_ns: int,
        cancel_event: asyncio.Event | None,
    ) -> AsyncIterator[StreamEvent]:
        att_names = [str(a.get("file_name", "attachment")) for a in request.attachments]
        body_md, critique, c_det, c_note = build_offline_conversational_turn(
            request.user_prompt,
            mode=request.mode,
            prior_claims=prior_claims,
            attachment_summaries=att_names,
            guardrail=request.guardrail,
        )
        sys_p = PERSONA_SYSTEM_PROMPTS.get(request.mode, PERSONA_SYSTEM_PROMPTS["adversary"])
        p_hash = compute_prompt_hash(sys_p)
        s_hash = compute_schema_hash(RawCritique)

        yield StreamEvent(
            "meta",
            {
                "request_id": request.request_id,
                "route": "offline_fallback",
                "provider": "offline_engine",
                "model_id": "deterministic-dialectic-v2",
                "is_offline_fallback": True,
                "fallback_reason": fallback_reason,
                "prompt_hash": p_hash,
                "schema_hash": s_hash,
            },
        )

        # Stream tokens smoothly in natural phrase chunks so stop-generation & UI pacing work identically offline.
        tokens = re.findall(r"\S+\s*|\n+", body_md)
        ttft_ms: float | None = None
        seq = 0
        step = 3
        for idx in range(0, len(tokens), step):
            if cancel_event is not None and cancel_event.is_set():
                yield StreamEvent("done", {"finish_reason": "cancelled"})
                return
            piece = "".join(tokens[idx : idx + step])
            seq += 1
            if ttft_ms is None:
                ttft_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
            yield StreamEvent("delta", {"seq": seq, "text": piece})
            await asyncio.sleep(0.008)

        if critique is not None and request.include_audit and request.mode != "standard":
            audit_payload = critique.model_dump()
            audit_payload["contradiction_detected"] = c_det
            audit_payload["contradiction_note"] = c_note
            audit_payload["is_offline_fallback"] = True
            yield StreamEvent("audit", audit_payload)

        ptoks = estimate_token_count(request.user_prompt)
        ctoks = estimate_token_count(body_md)
        total_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)

        record_usage_ledger(
            route="offline_fallback",
            provider="offline_engine",
            model_id="deterministic-dialectic-v2",
            chat_id=request.chat_id,
            message_id=request.message_id,
            prompt_tokens=ptoks,
            completion_tokens=ctoks,
            ttft_ms=ttft_ms or 0.1,
            latency_ms=total_ms,
            http_status=200,
            db_path=self.db_path,
        )
        yield StreamEvent(
            "usage",
            {"prompt_tokens": ptoks, "completion_tokens": ctoks, "ttft_ms": ttft_ms, "latency_ms": total_ms},
        )
        yield StreamEvent("done", {"finish_reason": "stop"})
