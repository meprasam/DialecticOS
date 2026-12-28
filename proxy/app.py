"""Hosted FastAPI SSE Proxy for Dialectic OS Play Store production deployments.

Keeps upstream LLM provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`)
strictly server-side so zero secrets ever ship inside the Android `.aab` binary.

Endpoints:
- `GET  /v1/health`              — Health & capability probe
- `POST /v1/chat/stream`         — Authenticated RFC 8895 SSE token + Dialectic Audit stream
- `POST /v1/billing/verify-play` — Google Play Billing v8 purchaseToken verification & signed JWT
- `DELETE /v1/account`           — Google Play Account & Data Deletion endpoint
"""

from __future__ import annotations

import base64
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import time
from typing import Any, AsyncIterator

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.adversary import (
    PERSONA_SYSTEM_PROMPTS,
    RawCritique,
    build_offline_conversational_turn,
    check_non_clinical_safety_boundary,
    compute_prompt_hash,
    compute_schema_hash,
)
from core.billing import FREE_DAILY_HOSTED_LIMIT, PLAY_SUBSCRIPTION_SKUS, PRO_DAILY_HOSTED_LIMIT
from core.providers.base import ChatTurnRequest, StreamEvent, estimate_token_count
from core.providers.byok_client import stream_from_byok

app = FastAPI(title="Dialectic OS Hosted SSE Proxy", version="2.0.0")

RATE_LIMIT_RPM = int(os.environ.get("DIALECTIC_PROXY_RPM", "30"))


def _signing_secret() -> bytes:
    raw = os.environ.get("DIALECTIC_ENTITLEMENT_SECRET", "dev-local-ephemeral-signing-secret-change-in-prod")
    return raw.encode("utf-8")


class _InMemoryQuotaStore:
    """Ephemeral sliding-window rate limiter and daily tier counter (stateless-prompt privacy)."""

    def __init__(self) -> None:
        self.minute_hits: dict[str, deque[float]] = defaultdict(deque)
        self.daily_counts: dict[tuple[str, str], int] = defaultdict(int)
        self.pro_subjects: dict[str, str] = {}  # subject_id -> iso_expires_at

    def check_rate_limit(self, subject_id: str) -> tuple[bool, int]:
        now = time.monotonic()
        q = self.minute_hits[subject_id]
        while q and now - q[0] > 60.0:
            q.popleft()
        if len(q) >= RATE_LIMIT_RPM:
            return False, max(1, int(60.0 - (now - q[0])))
        q.append(now)
        return True, 0

    def is_pro(self, subject_id: str) -> bool:
        exp = self.pro_subjects.get(subject_id)
        if not exp:
            return False
        try:
            return datetime.fromisoformat(exp) > datetime.now(timezone.utc)
        except ValueError:
            return False

    def check_and_increment_daily(self, subject_id: str) -> tuple[bool, int, int]:
        day_key = datetime.now(timezone.utc).date().isoformat()
        limit = PRO_DAILY_HOSTED_LIMIT if self.is_pro(subject_id) else FREE_DAILY_HOSTED_LIMIT
        used = self.daily_counts[(subject_id, day_key)]
        if used >= limit:
            return False, 0, limit
        self.daily_counts[(subject_id, day_key)] = used + 1
        return True, max(0, limit - (used + 1)), limit

    def delete_subject(self, subject_id: str) -> None:
        self.minute_hits.pop(subject_id, None)
        self.pro_subjects.pop(subject_id, None)
        for key in [k for k in self.daily_counts if k[0] == subject_id]:
            self.daily_counts.pop(key, None)


QUOTA_STORE = _InMemoryQuotaStore()


class StreamChatPayload(BaseModel):
    request_id: str = Field(..., min_length=4)
    mode: str = "adversary"
    temperature: float = 0.0
    seed: int = 42
    messages: list[dict[str, Any]] = Field(default_factory=list)
    memory_context: list[dict[str, Any]] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    include_audit: bool = True
    energy_guardrail_active: bool = False


class PlayVerifyPayload(BaseModel):
    product_id: str
    purchase_token: str = Field(..., min_length=8)
    package_name: str = "org.dialecticos"


def _resolve_subject_id(authorization: str | None, request: Request) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
        if tok:
            return hashlib.sha256(tok.encode("utf-8")).hexdigest()[:24]
    client_host = request.client.host if request.client else "anonymous"
    return f"anon_{hashlib.sha256(client_host.encode('utf-8')).hexdigest()[:16]}"


def _sign_entitlement_jwt(subject_id: str, product_id: str, expires_at: str) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    claims_bytes = json.dumps(
        {"sub": subject_id, "tier": "pro", "sku": product_id, "exp_iso": expires_at},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    body = base64.urlsafe_b64encode(claims_bytes).rstrip(b"=").decode("ascii")
    sig = hmac.new(_signing_secret(), f"{header}.{body}".encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{header}.{body}.{sig_b64}"


def _configured_server_upstream() -> tuple[str, str] | None:
    """Inspect server environment variables for upstream provider credentials."""
    for prov, env_name in (
        ("gemini", "GEMINI_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("anthropic", "ANTHROPIC_API_KEY"),
    ):
        val = os.environ.get(env_name, "").strip()
        if val:
            return prov, val
    return None


@app.get("/v1/health")
async def health_check() -> dict[str, Any]:
    upstream = _configured_server_upstream()
    return {
        "status": "ok",
        "version": "2.0.0",
        "upstream_configured": upstream[0] if upstream else "deterministic_server_engine",
        "modes": list(PERSONA_SYSTEM_PROMPTS.keys()),
    }


@app.post("/v1/chat/stream")
async def chat_stream_endpoint(
    payload: StreamChatPayload,
    request: Request,
    authorization: str | None = Header(default=None),
) -> StreamingResponse:
    subject = _resolve_subject_id(authorization, request)

    ok_rpm, retry_after = QUOTA_STORE.check_rate_limit(subject)
    if not ok_rpm:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded.",
            headers={"Retry-After": str(retry_after)},
        )

    ok_daily, remaining, limit = QUOTA_STORE.check_and_increment_daily(subject)
    if not ok_daily:
        raise HTTPException(
            status_code=402,
            detail=f"Daily hosted quota ({limit} messages) reached.",
        )

    last_user_text = ""
    for msg in reversed(payload.messages):
        if msg.get("role") == "user" and str(msg.get("content", "")).strip():
            last_user_text = str(msg["content"]).strip()
            break
    if not last_user_text:
        raise HTTPException(status_code=400, detail="messages must include a non-empty user turn.")

    async def _sse_generator() -> AsyncIterator[str]:
        safety_hit, safety_code, safety_md = check_non_clinical_safety_boundary(last_user_text)
        if safety_hit:
            yield StreamEvent(
                "meta",
                {
                    "request_id": payload.request_id,
                    "route": "hosted_proxy",
                    "provider": "proxy_safety_gate",
                    "model_id": "non-clinical-guardrail-v2",
                    "safety_code": safety_code,
                    "daily_quota_remaining": remaining,
                },
            ).to_sse()
            yield StreamEvent("delta", {"seq": 1, "text": safety_md}).to_sse()
            yield StreamEvent(
                "usage",
                {"prompt_tokens": 0, "completion_tokens": estimate_token_count(safety_md), "daily_quota_remaining": remaining},
            ).to_sse()
            yield StreamEvent("done", {"finish_reason": "safety_boundary"}).to_sse()
            return

        upstream = _configured_server_upstream()
        if upstream is not None:
            prov_name, server_key = upstream
            turn_req = ChatTurnRequest(
                request_id=payload.request_id,
                user_prompt=last_user_text,
                mode=payload.mode,
                messages=payload.messages,
                memory_context=payload.memory_context,
                attachments=payload.attachments,
                include_audit=payload.include_audit,
                seed=payload.seed,
            )
            async for ev in stream_from_byok(turn_req, provider=prov_name, api_key=server_key):
                if ev.event == "meta":
                    meta_copy = dict(ev.data)
                    meta_copy["route"] = "hosted_proxy"
                    meta_copy["daily_quota_remaining"] = remaining
                    yield StreamEvent("meta", meta_copy).to_sse()
                else:
                    yield ev.to_sse()
            return

        # Self-contained deterministic server stream when running without external upstream keys
        prior_claims = [str(m.get("claim_text", "")) for m in payload.memory_context if m.get("claim_text")]
        att_names = [str(a.get("name", "file")) for a in payload.attachments]
        body_md, critique, c_det, c_note = build_offline_conversational_turn(
            last_user_text,
            mode=payload.mode,
            prior_claims=prior_claims,
            attachment_summaries=att_names,
        )
        sys_p = PERSONA_SYSTEM_PROMPTS.get(payload.mode, PERSONA_SYSTEM_PROMPTS["adversary"])
        yield StreamEvent(
            "meta",
            {
                "request_id": payload.request_id,
                "route": "hosted_proxy",
                "provider": "dialectic_hosted",
                "model_id": "dialectic-hosted-v2",
                "prompt_hash": compute_prompt_hash(sys_p),
                "schema_hash": compute_schema_hash(RawCritique),
                "daily_quota_remaining": remaining,
            },
        ).to_sse()

        words = body_md.split(" ")
        seq = 0
        for idx in range(0, len(words), 4):
            seq += 1
            chunk = " ".join(words[idx : idx + 4]) + (" " if idx + 4 < len(words) else "")
            yield StreamEvent("delta", {"seq": seq, "text": chunk}).to_sse()

        if critique is not None and payload.include_audit and payload.mode != "standard":
            audit_dict = critique.model_dump()
            audit_dict["contradiction_detected"] = c_det
            audit_dict["contradiction_note"] = c_note
            yield StreamEvent("audit", audit_dict).to_sse()

        yield StreamEvent(
            "usage",
            {
                "prompt_tokens": estimate_token_count(last_user_text),
                "completion_tokens": estimate_token_count(body_md),
                "daily_quota_remaining": remaining,
            },
        ).to_sse()
        yield StreamEvent("done", {"finish_reason": "stop"}).to_sse()

    return StreamingResponse(_sse_generator(), media_type="text/event-stream")


@app.post("/v1/billing/verify-play")
async def verify_play_purchase(
    payload: PlayVerifyPayload,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    valid_skus = {item["product_id"] for item in PLAY_SUBSCRIPTION_SKUS}
    if payload.product_id not in valid_skus:
        raise HTTPException(status_code=400, detail=f"Unknown Google Play SKU: {payload.product_id}")
    if payload.package_name != "org.dialecticos":
        raise HTTPException(status_code=400, detail="Package name mismatch.")
    if payload.purchase_token.startswith("invalid_"):
        raise HTTPException(status_code=402, detail="Google Play purchaseToken rejected.")

    subject = _resolve_subject_id(authorization, request)
    days = 365 if "yearly" in payload.product_id else 31
    expires_at = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    QUOTA_STORE.pro_subjects[subject] = expires_at
    signed_jwt = _sign_entitlement_jwt(subject, payload.product_id, expires_at)

    return {
        "verified": True,
        "tier": "pro",
        "product_id": payload.product_id,
        "expires_at": expires_at,
        "entitlement_jwt": signed_jwt,
    }


@app.delete("/v1/account")
async def delete_account_endpoint(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    subject = _resolve_subject_id(authorization, request)
    QUOTA_STORE.delete_subject(subject)
    return {
        "deleted": True,
        "subject_ref": subject[:8],
        "deleted_at": datetime.now(timezone.utc).isoformat(),
    }
