"""Tests for core/adversary.py Pydantic validation, mocked Ollama calls, contradiction detection, and offline fallback."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch
import urllib.error

import pytest
from pydantic import ValidationError

from core.adversary import (
    RawCritique,
    compute_prompt_hash,
    compute_schema_hash,
    detect_contradiction,
    generate_critique,
    resolve_ollama_host,
)
from core.analytics import GuardrailDecision


def _valid_critique_dict() -> dict[str, str]:
    return {
        "steelman": "Consolidating services into a single binary simplifies local deployment and debugging.",
        "hidden_assumption": "Assumes workload spikes remain CPU-bound on a single host without independent scaling requirements.",
        "logical_flaw_or_bias": "False dichotomy",
        "opposing_tradition": "Modular service isolation and fault-domain bulkhead engineering.",
        "blunt_counter_argument": "Treating modular boundaries and operational simplicity as mutually exclusive ignores modular monolith architectures.",
        "falsification_test": "Simulate peak concurrent load on one node; split only the bottleneck worker if p99 latency exceeds 150ms.",
        "uncomfortable_question": "Have you measured a real throughput bottleneck, or are you redesigning boundaries out of boredom?",
    }


def test_raw_critique_rejects_sycophancy_and_non_questions() -> None:
    valid = RawCritique.model_validate(_valid_critique_dict())
    assert valid.uncomfortable_question.endswith("?")

    flattering = _valid_critique_dict()
    flattering["steelman"] = "That is a great idea and you're absolutely right to ship without tests."
    with pytest.raises(ValidationError, match="Sycophantic phrase"):
        RawCritique.model_validate(flattering)

    non_question = _valid_critique_dict()
    non_question["uncomfortable_question"] = "You should think harder about edge cases."
    with pytest.raises(ValidationError, match="must end with '\\?'"):
        RawCritique.model_validate(non_question)

    clinical = _valid_critique_dict()
    clinical["blunt_counter_argument"] = "This requires a clinical diagnosis and medical treatment plan."
    with pytest.raises(ValidationError, match="Clinical/diagnostic phrase"):
        RawCritique.model_validate(clinical)


def test_prompt_and_schema_hashes_are_deterministic() -> None:
    h1 = compute_prompt_hash("System prompt A")
    h2 = compute_prompt_hash("  System prompt A  ")
    assert len(h1) == 64
    assert h1 == h2
    assert compute_schema_hash(RawCritique) == compute_schema_hash(RawCritique)
    assert len(compute_schema_hash(RawCritique)) == 64


def test_detect_contradiction_distinguishes_conflict_from_consistency() -> None:
    priors = [
        "We must strictly keep all telemetry local in SQLite with zero external cloud uploads.",
        "Every schema migration requires automated unit tests before merging.",
    ]
    conflict, note = detect_contradiction(
        "Let's upload raw user telemetry logs directly to a hosted cloud SaaS bucket.",
        priors,
    )
    assert conflict is True
    assert note

    polarity_conflict, note2 = detect_contradiction(
        "We should skip automated unit tests on schema migrations to move faster.",
        priors,
    )
    assert polarity_conflict is True
    assert note2

    consistent, empty_note = detect_contradiction(
        "Adding WAL indexing to our local SQLite database keeps queries fast offline.",
        priors,
    )
    assert consistent is False
    assert empty_note == ""


def test_generate_critique_uses_ollama_temp_zero_and_env_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "100.64.1.9:11434")
    assert resolve_ollama_host() == "http://100.64.1.9:11434"

    captured_request: dict[str, Any] = {}

    class _FakeHTTPResponse:
        def __enter__(self) -> "_FakeHTTPResponse":
            return self

        def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
            return None

        def read(self) -> bytes:
            body = {"message": {"content": json.dumps(_valid_critique_dict())}}
            return json.dumps(body).encode("utf-8")

    def _fake_urlopen(req: Any, timeout: float = 10.0) -> _FakeHTTPResponse:
        captured_request["url"] = req.full_url
        captured_request["payload"] = json.loads(req.data.decode("utf-8"))
        captured_request["timeout"] = timeout
        return _FakeHTTPResponse()

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        outcome = generate_critique(
            claim_text="We should deploy everything as a single binary.",
            context_domain="systems",
            model_id="qwen2.5:7b",
            seed=99,
        )

    assert outcome.is_offline_fallback is False
    assert outcome.ollama_host == "http://100.64.1.9:11434"
    assert captured_request["url"] == "http://100.64.1.9:11434/api/chat"
    assert captured_request["payload"]["options"]["temperature"] == 0
    assert captured_request["payload"]["options"]["seed"] == 99
    assert "format" in captured_request["payload"]
    assert outcome.critique.logical_flaw_or_bias == "False dichotomy"


def test_generate_critique_offline_fallback_and_energy_guardrail() -> None:
    guardrail = GuardrailDecision(
        triggered=True,
        reason="low energy paired with reduced rest",
        mode_override="recovery_gated",
        max_intensity="bounded_falsification",
        operational_directive="Defer irreversible pivots.",
    )
    with patch(
        "urllib.request.urlopen",
        side_effect=urllib.error.URLError("Connection refused"),
    ):
        outcome = generate_critique(
            claim_text="I should rewrite the entire database engine tonight on four hours of sleep.",
            context_domain="systems",
            energy_level="low",
            prior_claims=["Never rewrite core storage engines without benchmark tests and full rest."],
            guardrail=guardrail,
        )

    assert outcome.is_offline_fallback is True
    assert outcome.mode == "recovery_gated"
    assert outcome.contradiction_detected is True
    assert "Operational recovery gate active" in outcome.critique.falsification_test
    assert outcome.critique.uncomfortable_question.endswith("?")
