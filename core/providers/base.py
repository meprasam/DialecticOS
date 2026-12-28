"""Typed streaming contract, error taxonomy, and request models for multi-provider routing."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from core.analytics import GuardrailDecision


@dataclass(frozen=True)
class StreamEvent:
    """Normalized SSE / internal streaming event (`meta`, `delta`, `audit`, `usage`, `error`, `done`)."""

    event: str
    data: dict[str, Any]

    def to_sse(self) -> str:
        """Serialize event to RFC 8895 Server-Sent Events wire format."""
        payload = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"event: {self.event}\ndata: {payload}\n\n"


class ProviderError(Exception):
    """Structured error raised by Hosted Proxy, BYOK, or LAN Ollama adapters."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool = False,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.retry_after_s = retry_after_s


@dataclass
class ChatTurnRequest:
    """Normalized multi-provider chat turn request."""

    request_id: str
    user_prompt: str
    mode: str = "adversary"
    messages: list[dict[str, Any]] = field(default_factory=list)
    memory_context: list[dict[str, Any]] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    route_preference: str = "auto"  # 'auto' | 'hosted_proxy' | 'byok' | 'ollama_lan' | 'offline_fallback'
    byok_provider: str = "openai"   # 'openai' | 'anthropic' | 'gemini'
    model_override: str | None = None
    proxy_url: str | None = None
    ollama_host: str | None = None
    seed: int = 42
    include_audit: bool = True
    guardrail: GuardrailDecision | None = None
    allow_offline_fallback: bool = True
    chat_id: str | None = None
    message_id: str | None = None


def estimate_token_count(text: str) -> int:
    """Fast heuristic token estimator (~4 chars/token) when an upstream stream omits usage stats."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)
