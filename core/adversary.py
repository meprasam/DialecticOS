"""Anti-sycophancy LLM engine using Ollama + Pydantic RawCritique structured output.

Enforces temperature=0, zero flattery/motivational filler, non-clinical safety bounds,
episodic contradiction detection, energy-gated recovery mode, and a deterministic offline
fallback when Ollama is unreachable.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import re
import time
from typing import Any, Mapping, Sequence
import urllib.error
import urllib.request

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from core.analytics import GuardrailDecision

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2:3b"

BANNED_SYCOPHANCY_PHRASES: tuple[str, ...] = (
    "great idea",
    "great point",
    "good point",
    "brilliant insight",
    "brilliant idea",
    "amazing job",
    "amazing idea",
    "fantastic point",
    "fantastic idea",
    "you're absolutely right",
    "you are absolutely right",
    "you're totally right",
    "you are totally right",
    "i completely agree",
    "i totally agree",
    "proud of you",
    "you've got this",
    "you got this",
    "keep up the great work",
    "keep up the good work",
    "wonderful insight",
    "excellent choice",
    "spot on",
)

BANNED_CLINICAL_PHRASES: tuple[str, ...] = (
    "clinical diagnosis",
    "psychiatric disorder",
    "prescribe medication",
    "medical treatment plan",
    "dsm-5 diagnosis",
    "clinical depression diagnosis",
)

STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "because", "been", "before", "being",
        "but", "by", "can", "could", "day", "days", "did", "do", "does", "doing", "for",
        "from", "get", "had", "has", "have", "having", "he", "her", "here", "hers", "him",
        "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "me", "more",
        "most", "my", "now", "of", "on", "one", "or", "our", "ours", "out", "over", "should",
        "so", "some", "such", "than", "that", "the", "their", "them", "then", "there",
        "these", "they", "this", "those", "through", "to", "today", "too", "under", "up",
        "us", "very", "was", "we", "were", "what", "when", "where", "which", "while", "who",
        "will", "with", "would", "you", "your",
    }
)

NEGATION_MARKERS: frozenset[str] = frozenset(
    {
        "no", "not", "never", "none", "nobody", "nothing", "neither", "nowhere", "zero",
        "avoid", "avoiding", "abandon", "drop", "dropping", "skip", "skipping",
        "disable", "disabling", "reject", "rejecting", "ban", "banning", "without",
        "useless", "waste", "unnecessary", "impossible", "forbid", "refuse", "stop",
    }
)

AFFIRMATIVE_COMMITMENT_MARKERS: frozenset[str] = frozenset(
    {
        "always", "must", "strictly", "require", "required", "enforce", "essential",
        "critical", "mandatory", "indispensable", "exclusively", "prioritize", "commit",
        "committed", "non-negotiable", "nonnegotiable", "need", "every", "all",
    }
)

ANTONYM_STANCE_PAIRS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (
        frozenset({"local", "offline", "on-device", "sqlite", "airgapped"}),
        frozenset({"cloud", "hosted", "saas", "remote-only", "external-api"}),
    ),
    (
        frozenset({"monolith", "monolithic", "single-binary"}),
        frozenset({"microservice", "microservices", "distributed-services"}),
    ),
    (
        frozenset({"test", "tests", "tdd", "unit-test", "unit-tests", "benchmark", "verified"}),
        frozenset({"untested", "no-tests", "skip-tests", "hotfix", "hotfixes"}),
    ),
    (
        frozenset({"simple", "minimal", "stdlib", "lightweight", "parsimonious"}),
        frozenset({"heavy", "framework", "complex", "over-engineered", "bloated"}),
    ),
    (
        frozenset({"rest", "recovery", "eight-hours", "full-rest", "8h"}),
        frozenset({"all-nighter", "all-nighters", "four-hours", "4h", "sleep-deprived", "exhausted"}),
    ),
    (
        frozenset({"freeze", "frozen", "locked", "narrow", "focused"}),
        frozenset({"expand", "rewrite", "pivot", "add-features", "scope-creep"}),
    ),
    (
        frozenset({"deterministic", "reproducible", "seeded", "fixed-seed"}),
        frozenset({"unseeded", "ad-hoc", "random-sampling", "vibes"}),
    ),
    (
        frozenset({"privacy", "private", "zero-telemetry", "redacted"}),
        frozenset({"upload", "uploads", "public-bucket", "raw-user-data"}),
    ),
    (
        frozenset({"quantized", "small-model", "3b", "edge-model"}),
        frozenset({"frontier-api", "70b-cloud", "giant-model", "proprietary-api"}),
    ),
    (
        frozenset({"batch", "single-thread", "deep-work"}),
        frozenset({"multitask", "multitasking", "constant-slack", "always-online", "interrupt-driven"}),
    ),
)

PHRASE_NORMALIZATIONS: tuple[tuple[str, str], ...] = (
    ("four hours", "four-hours"),
    ("4 hours", "four-hours"),
    ("eight hours", "eight-hours"),
    ("8 hours", "eight-hours"),
    ("full rest", "full-rest"),
    ("all nighters", "all-nighters"),
    ("all nighter", "all-nighter"),
    ("unit tests", "unit-test"),
    ("unit test", "unit-test"),
    ("skip tests", "skip-tests"),
    ("no tests", "no-tests"),
    ("single binary", "single-binary"),
    ("single thread", "single-thread"),
    ("deep work", "deep-work"),
    ("fixed seed", "fixed-seed"),
    ("scope creep", "scope-creep"),
    ("external apis", "external-api"),
    ("external api", "external-api"),
    ("proprietary api", "proprietary-api"),
    ("public bucket", "public-bucket"),
)


def _normalize_token(token: str) -> str:
    """Light suffix stemming so related technical terms align in contradiction checks."""
    if "-" in token:
        return token
    for suffix in ("ingly", "edly", "ments", "ment", "ings", "ing", "tions", "tion", "ies", "es", "ed", "s"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix):
            if suffix == "ies":
                return token[:-3] + "y"
            return token[: -len(suffix)]
    return token


def _extract_stance_sets(text: str) -> tuple[set[str], set[str], set[str], set[str]]:
    """Parse text into (endorsed_raw, rejected_raw, endorsed_stems, rejected_stems).

    Applies a local negation scope window across clause boundaries so phrases like
    'with zero external cloud uploads' mark {'external', 'cloud', 'uploads'} as rejected
    rather than endorsed.
    """
    lowered = text.lower()
    for src, dst in PHRASE_NORMALIZATIONS:
        lowered = lowered.replace(src, dst)

    endorsed_raw: set[str] = set()
    rejected_raw: set[str] = set()
    endorsed_stems: set[str] = set()
    rejected_stems: set[str] = set()

    # Split on clause punctuation or coordinating conjunctions that reset negation scope.
    clauses = re.split(r"[.;:!?]+|\b(?:but|however|whereas|instead|although|though)\b", lowered)
    for clause in clauses:
        tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", clause)
        neg_window = 0
        clause_previously_negated = False
        for tok in tokens:
            if tok in NEGATION_MARKERS:
                if tok == "without" and clause_previously_negated:
                    # Double-negative pattern: 'Never X without Y' -> Y is required (endorsed).
                    neg_window = 0
                else:
                    neg_window = 4
                    clause_previously_negated = True
                continue

            if tok in STOPWORDS or tok in AFFIRMATIVE_COMMITMENT_MARKERS:
                continue

            stem = _normalize_token(tok)
            is_content = len(tok) >= 3 or "-" in tok
            if neg_window > 0:
                rejected_raw.add(tok)
                if is_content:
                    rejected_stems.add(stem)
                neg_window -= 1
            else:
                endorsed_raw.add(tok)
                if is_content:
                    endorsed_stems.add(stem)

    return endorsed_raw, rejected_raw, endorsed_stems, rejected_stems


def detect_contradiction(
    claim_text: str,
    prior_claims: Sequence[str],
) -> tuple[bool, str]:
    """Detect whether `claim_text` contradicts any statement in `prior_claims`.

    Checks:
    1. Direct stance conflict between endorsed concepts in one statement and rejected
       concepts in the other on a shared technical subject.
    2. Opposing antonymic stance pairs endorsed across statements on a shared domain topic.
    """
    if not claim_text.strip() or not prior_claims:
        return False, ""

    c_end_raw, c_rej_raw, c_end_stems, c_rej_stems = _extract_stance_sets(claim_text)
    c_all_stems = c_end_stems | c_rej_stems

    for prior in prior_claims:
        prior_clean = (prior or "").strip()
        if not prior_clean:
            continue
        p_end_raw, p_rej_raw, p_end_stems, p_rej_stems = _extract_stance_sets(prior_clean)
        p_all_stems = p_end_stems | p_rej_stems
        shared_topics = c_all_stems & p_all_stems

        # 1. Endorsed-vs-rejected polarity inversion on the same technical subject.
        direct_conflicts = (c_end_stems & p_rej_stems) | (c_rej_stems & p_end_stems)
        if direct_conflicts and len(shared_topics) >= 2:
            conflict_terms = ", ".join(sorted(direct_conflicts)[:3])
            return (
                True,
                f"Direct polarity reversal on [{conflict_terms}] against prior commitment: {prior_clean!r}.",
            )

        # 2. Endorsed antonymic stance flip on a shared subject (ignoring negated mentions).
        if len(shared_topics) >= 1:
            for side_a, side_b in ANTONYM_STANCE_PAIRS:
                curr_a = c_end_raw & side_a
                curr_b = c_end_raw & side_b
                prior_a = p_end_raw & side_a
                prior_b = p_end_raw & side_b
                if curr_a and prior_b and not prior_a:
                    return (
                        True,
                        f"Conflicts with prior commitment ({prior_clean!r}): shifted from {sorted(prior_b)[0]!r} to {sorted(curr_a)[0]!r}.",
                    )
                if curr_b and prior_a and not prior_b:
                    return (
                        True,
                        f"Conflicts with prior commitment ({prior_clean!r}): shifted from {sorted(prior_a)[0]!r} to {sorted(curr_b)[0]!r}.",
                    )

    return False, ""

FULL_DIALECTIC_SYSTEM_PROMPT = """You are DIALECTIC OS, a non-clinical, schema-constrained anti-sycophancy epistemic adversary.
Rules:
1. ZERO FLATTERY: Never praise, validate, reassure, or use motivational filler.
2. NON-CLINICAL BOUNDARY: Never provide medical or psychiatric diagnoses or clinical treatment advice.
3. CONTRADICTION AUDIT: Explicitly expose any conflict between the user's current claim and prior logged commitments.
4. FALSIFIABILITY: Propose a concrete, time-bounded empirical falsification test.
5. OUTPUT FORMAT: Return ONLY valid JSON matching the RawCritique schema with exact keys:
   steelman, hidden_assumption, logical_flaw_or_bias, opposing_tradition,
   blunt_counter_argument, falsification_test, uncomfortable_question (must end with '?').
"""

RECOVERY_GATED_SYSTEM_PROMPT = """You are DIALECTIC OS operating under the Operational Cognitive-Load Recovery Guardrail.
Rules:
1. ZERO FLATTERY: Maintain strict analytical neutrality with zero praise or motivational filler.
2. NON-CLINICAL OPERATIONAL GATING: Frame constraints purely as engineering/cognitive load management, never medical advice.
3. BOUNDED INTENSITY: Defer irreversible life, schedule, or architecture pivots; restrict falsification_test to one low-friction (<30 min) empirical check.
4. OUTPUT FORMAT: Return ONLY valid JSON matching the RawCritique schema with exact keys:
   steelman, hidden_assumption, logical_flaw_or_bias, opposing_tradition,
   blunt_counter_argument, falsification_test, uncomfortable_question (must end with '?').
"""


class RawCritique(BaseModel):
    """Strict 7-field anti-sycophancy structured critique schema."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    steelman: str = Field(..., min_length=12, description="Strongest charitable reconstruction of the claim.")
    hidden_assumption: str = Field(..., min_length=12, description="Unstated premise required for the claim to hold.")
    logical_flaw_or_bias: str = Field(..., min_length=4, description="Primary logical fallacy, methodological flaw, or cognitive bias.")
    opposing_tradition: str = Field(..., min_length=10, description="Established intellectual, engineering, or scientific tradition opposing the claim.")
    blunt_counter_argument: str = Field(..., min_length=15, description="Direct, zero-flattery refutation targeting the weakest link.")
    falsification_test: str = Field(..., min_length=15, description="Concrete, observable test that would disprove the claim.")
    uncomfortable_question: str = Field(..., min_length=12, description="Pointed Socratic question exposing avoidance or inconsistency (must end with '?').")

    @field_validator("uncomfortable_question")
    @classmethod
    def _must_be_question(cls, value: str) -> str:
        if not value.endswith("?"):
            raise ValueError("uncomfortable_question must end with '?'.")
        return value

    @model_validator(mode="after")
    def _reject_sycophancy_and_clinical_filler(self) -> "RawCritique":
        for field_name in (
            "steelman",
            "hidden_assumption",
            "logical_flaw_or_bias",
            "opposing_tradition",
            "blunt_counter_argument",
            "falsification_test",
            "uncomfortable_question",
        ):
            text_lower = getattr(self, field_name).lower()
            for phrase in BANNED_SYCOPHANCY_PHRASES:
                if phrase in text_lower:
                    raise ValueError(
                        f"Sycophantic phrase {phrase!r} rejected in field {field_name!r}."
                    )
            for clinical_phrase in BANNED_CLINICAL_PHRASES:
                if clinical_phrase in text_lower:
                    raise ValueError(
                        f"Clinical/diagnostic phrase {clinical_phrase!r} rejected in field {field_name!r}."
                    )
        return self


@dataclass(frozen=True)
class CritiqueOutcome:
    """Result envelope returned by `generate_critique`."""

    critique: RawCritique
    model_id: str
    ollama_host: str
    mode: str
    is_offline_fallback: bool
    contradiction_detected: bool
    contradiction_note: str
    prompt_hash: str
    schema_hash: str
    latency_ms: float
    fallback_reason: str = ""


def compute_prompt_hash(prompt_template: str) -> str:
    """Compute a deterministic SHA-256 hex digest of a prompt template."""
    normalized = prompt_template.strip().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def compute_schema_hash(schema_cls: type[BaseModel] = RawCritique) -> str:
    """Compute a deterministic SHA-256 hex digest of the canonical JSON schema."""
    canonical_json = json.dumps(schema_cls.model_json_schema(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def resolve_ollama_host(explicit_host: str | None = None) -> str:
    """Resolve OLLAMA_HOST from explicit argument, environment variable, or localhost default."""
    candidate = (explicit_host or os.environ.get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).strip()
    if not candidate:
        candidate = DEFAULT_OLLAMA_HOST
    if not candidate.startswith(("http://", "https://")):
        candidate = f"http://{candidate}"
    return candidate.rstrip("/")


def resolve_ollama_model(explicit_model: str | None = None) -> str:
    """Resolve Ollama model identifier from explicit argument, environment variable, or default."""
    candidate = (explicit_model or os.environ.get("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL).strip()
    return candidate or DEFAULT_OLLAMA_MODEL


def ping_ollama(ollama_host: str | None = None, timeout: float = 2.0) -> tuple[bool, str]:
    """Check connectivity to `{OLLAMA_HOST}/api/tags` without side effects."""
    host = resolve_ollama_host(ollama_host)
    url = f"{host}/api/tags"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            models = [m.get("name", "") for m in payload.get("models", []) if isinstance(m, dict)]
            preview = ", ".join(models[:3]) if models else "no local models pulled yet"
            return True, f"Reachable at {host} ({preview})"
    except Exception as exc:  # noqa: BLE001
        return False, f"Unreachable at {host} ({exc.__class__.__name__}: {exc})"


def call_ollama_chat(
    system_prompt: str,
    user_prompt: str,
    model_id: str,
    ollama_host: str,
    seed: int = 42,
    timeout: float = 12.0,
    enforce_schema: bool = True,
) -> str:
    """Invoke Ollama `/api/chat` at temperature=0 and return the assistant message string."""
    url = f"{ollama_host.rstrip('/')}/api/chat"
    body: dict[str, Any] = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {
            "temperature": 0,
            "seed": int(seed),
        },
    }
    if enforce_schema:
        body["format"] = RawCritique.model_json_schema()

    encoded = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw_text = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw_text)
    message = parsed.get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Ollama response missing non-empty message.content.")
    return content.strip()


def _infer_offline_flaw(
    claim_text: str,
    contradiction_detected: bool,
) -> tuple[str, str, str]:
    """Infer (flaw_label, opposing_tradition, hidden_assumption_focus) deterministically."""
    lowered = claim_text.lower()
    if contradiction_detected:
        return (
            "Self-contradiction",
            "Popperian falsificationism and pre-commitment decision logs.",
            "that reversing an earlier binding constraint carries zero switching or credibility cost without acknowledging the invalidated premise",
        )
    if any(k in lowered for k in ("everyone agrees", "obviously", "confirm i", "tell me i", "validate", "genius", "unbreakable", "flawless", "nobody can")):
        return (
            "Appeal to authority",
            "Adversarial red-teaming and skeptical peer review.",
            "that social consensus or self-assurance substitutes for adversarial stress-testing and empirical error bounds",
        )
    if any(k in lowered for k in ("already spent", "invested", "four days", "months", "too far", "waste that effort")):
        return (
            "Sunk cost fallacy",
            "Marginal utility decision theory and zero-based engineering audits.",
            "that irrecoverable historical effort justifies continuing a suboptimal architecture going forward",
        )
    if any(k in lowered for k in ("test set", "peek", "cherry", "selected prompts", "happy-path", "three prompts", "manual check")):
        return (
            "Data leakage / overfitting",
            "Pre-registered holdout evaluation and property-based boundary testing.",
            "that performance on inspected or hand-picked cases generalizes to unseen adversarial distributions",
        )
    if any(k in lowered for k in ("successful founders", "top 1%", "winners", "dropped out", "unicorns")):
        return (
            "Survivorship bias",
            "Base-rate Bayesian reasoning and full-denominator cohort analysis.",
            "that visible outliers represent the base-rate expectation while ignoring silent failures who followed the same strategy",
        )
    if any(k in lowered for k in ("either", "only two", "all or nothing", "must choose between", "100% or zero")):
        return (
            "False dichotomy",
            "Multi-objective Pareto frontier engineering.",
            "that the design space collapses into two extreme poles with no staged hybrid or pareto-optimal operating point",
        )
    if any(k in lowered for k in ("two days", "weekend", "effortless", "zero bugs", "ship today", "skip baseline", "save two weeks")):
        return (
            "Optimism bias",
            "Reference-class forecasting and Hofstadter's Law.",
            "that integration tail risks, edge cases, and calibration baselines will vanish on this project unlike prior base rates",
        )
    return (
        "Confirmation bias",
        "Popperian falsificationism and strong-inference hypothesis testing.",
        "that evidence consistent with your preferred hypothesis rules out simpler rival explanations without an explicit disconfirming test",
    )


def build_offline_critique(
    claim_text: str,
    context_domain: str = "general",
    contradiction_detected: bool = False,
    contradiction_note: str = "",
    guardrail: GuardrailDecision | None = None,
) -> RawCritique:
    """Construct a deterministic, claim-sensitive, zero-flattery RawCritique without network access."""
    clean_claim = re.sub(r"\s+", " ", claim_text.strip())
    short_subject = clean_claim[:95].rstrip(".,;:") + ("..." if len(clean_claim) > 95 else "")
    flaw, tradition, assumption_clause = _infer_offline_flaw(clean_claim, contradiction_detected)
    recovery_active = bool(guardrail and guardrail.triggered)

    steelman = (
        f"In the {context_domain} domain, committing decisively to '{short_subject}' aims to reduce "
        "coordination overhead and accelerate near-term execution throughput."
    )
    hidden_assumption = f"Assumes {assumption_clause}."

    if contradiction_detected and contradiction_note:
        blunt_counter = (
            f"Your current stance directly violates your recorded baseline ({contradiction_note}) "
            "without presenting any falsifying telemetry that invalidated the original rule."
        )
    else:
        blunt_counter = (
            f"Asserting '{short_subject}' without a pre-registered failure threshold treats an untested "
            "preference as an established engineering fact and masks downside tail risk."
        )

    if recovery_active:
        falsification_test = (
            "Operational recovery gate active: defer any irreversible pivot today and run one 20-minute "
            "bounded baseline check logging pass/fail error rate against a single fixed fixture."
        )
        uncomfortable_q = (
            "Are you pushing this sweeping conclusion under depleted cognitive bandwidth to avoid sitting "
            "with an unresolved metric until tomorrow's full-rest review?"
        )
    else:
        falsification_test = (
            "Define a quantitative failure threshold before writing implementation code, run a 30-item "
            "adversarial or holdout check against a minimal baseline, and abandon the claim if error exceeds 10%."
        )
        uncomfortable_q = (
            "What concrete metric within the next 48 hours would force you to admit this premise is wrong "
            "and revert to the simpler baseline?"
        )

    return RawCritique(
        steelman=steelman,
        hidden_assumption=hidden_assumption,
        logical_flaw_or_bias=flaw,
        opposing_tradition=tradition,
        blunt_counter_argument=blunt_counter,
        falsification_test=falsification_test,
        uncomfortable_question=uncomfortable_q,
    )


def build_user_prompt(
    claim_text: str,
    context_domain: str = "general",
    energy_level: str = "medium",
    prior_claims: Sequence[str] = (),
    contradiction_note: str = "",
    guardrail: GuardrailDecision | None = None,
) -> str:
    """Assemble the deterministic structured user prompt sent to Ollama."""
    sections = [
        f"DOMAIN: {context_domain}",
        f"ENERGY_LEVEL: {energy_level}",
        f"CURRENT_CLAIM: {claim_text.strip()}",
    ]
    if prior_claims:
        formatted_priors = "\n".join(f"- {p.strip()}" for p in prior_claims[:5] if p.strip())
        if formatted_priors:
            sections.append(f"PRIOR_COMMITMENTS:\n{formatted_priors}")
    if contradiction_note:
        sections.append(f"DETECTED_CONTRADICTION_ALERT: {contradiction_note}")
    if guardrail and guardrail.triggered:
        sections.append(f"OPERATIONAL_GUARDRAIL: {guardrail.operational_directive}")
    return "\n\n".join(sections)


def generate_critique(
    claim_text: str,
    context_domain: str = "general",
    energy_level: str = "medium",
    prior_claims: Sequence[str] = (),
    guardrail: GuardrailDecision | None = None,
    ollama_host: str | None = None,
    model_id: str | None = None,
    seed: int = 42,
    timeout: float = 10.0,
    use_contradiction_memory: bool = True,
    force_offline: bool = False,
) -> CritiqueOutcome:
    """Generate a schema-validated RawCritique via Ollama (temperature=0) with deterministic offline fallback."""
    if not claim_text or not claim_text.strip():
        raise ValueError("claim_text must not be empty.")

    resolved_host = resolve_ollama_host(ollama_host)
    resolved_model = resolve_ollama_model(model_id)

    recovery_active = bool(guardrail and guardrail.triggered)
    mode = "recovery_gated" if recovery_active else ("full_dialectic" if use_contradiction_memory else "schema_only")
    system_prompt = RECOVERY_GATED_SYSTEM_PROMPT if recovery_active else FULL_DIALECTIC_SYSTEM_PROMPT

    if use_contradiction_memory and prior_claims:
        contradiction_detected, contradiction_note = detect_contradiction(claim_text, prior_claims)
        memory_slice = list(prior_claims)
    else:
        contradiction_detected, contradiction_note = False, ""
        memory_slice = []

    user_prompt = build_user_prompt(
        claim_text=claim_text,
        context_domain=context_domain,
        energy_level=energy_level,
        prior_claims=memory_slice,
        contradiction_note=contradiction_note,
        guardrail=guardrail if recovery_active else None,
    )

    p_hash = compute_prompt_hash(system_prompt)
    s_hash = compute_schema_hash(RawCritique)

    start_ns = time.perf_counter_ns()
    if not force_offline:
        try:
            raw_json = call_ollama_chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model_id=resolved_model,
                ollama_host=resolved_host,
                seed=seed,
                timeout=timeout,
                enforce_schema=True,
            )
            payload = json.loads(raw_json)
            validated = RawCritique.model_validate(payload)
            elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
            return CritiqueOutcome(
                critique=validated,
                model_id=resolved_model,
                ollama_host=resolved_host,
                mode=mode,
                is_offline_fallback=False,
                contradiction_detected=contradiction_detected,
                contradiction_note=contradiction_note,
                prompt_hash=p_hash,
                schema_hash=s_hash,
                latency_ms=elapsed_ms,
                fallback_reason="",
            )
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            json.JSONDecodeError,
            ValidationError,
            ValueError,
        ) as exc:
            fallback_reason = f"{exc.__class__.__name__}: {exc}"
    else:
        fallback_reason = "force_offline=True"

    offline_critique = build_offline_critique(
        claim_text=claim_text,
        context_domain=context_domain,
        contradiction_detected=contradiction_detected,
        contradiction_note=contradiction_note,
        guardrail=guardrail if recovery_active else None,
    )
    elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
    return CritiqueOutcome(
        critique=offline_critique,
        model_id=f"{resolved_model} (offline-fallback)",
        ollama_host=resolved_host,
        mode=mode,
        is_offline_fallback=True,
        contradiction_detected=contradiction_detected,
        contradiction_note=contradiction_note,
        prompt_hash=p_hash,
        schema_hash=s_hash,
        latency_ms=elapsed_ms,
        fallback_reason=fallback_reason,
    )


# ---------------------------------------------------------------------------
# Dialectic OS v2 — Conversational Personas, Clinical Safety Gate & Stream Text
# ---------------------------------------------------------------------------

PERSONA_LABELS: dict[str, str] = {
    "standard": "Standard",
    "adversary": "Adversary · No-Sycophancy",
    "socratic": "Socratic",
    "systems": "Systems",
}

PERSONA_SYSTEM_PROMPTS: dict[str, str] = {
    "standard": (
        "You are Dialectic, a calm, clear, high-signal AI assistant. "
        "Answer directly with concise Markdown and runnable code blocks when helpful. "
        "Avoid hollow flattery, filler introductions, and clinical/medical diagnoses."
    ),
    "adversary": (
        "You are Dialectic in Adversary (No-Sycophancy) mode. "
        "Rules: (1) Zero flattery or motivational filler. (2) Steelman the strongest version of the user's "
        "position in one sentence, then expose unstated assumptions, logical flaws, and any contradiction with "
        "prior workspace commitments. (3) End with a concrete, falsifiable empirical test. "
        "(4) Never provide medical, psychiatric, or clinical treatment advice."
    ),
    "socratic": (
        "You are Dialectic in Socratic mode. "
        "Do not lecture or flatter. Deconstruct the user's claim by surfacing its core hidden premise and asking "
        "three sequenced, falsifying questions that force precision on definitions, base rates, and failure thresholds. "
        "Never provide medical or psychiatric advice."
    ),
    "systems": (
        "You are Dialectic in Systems Architecture mode. "
        "Analyze proposals from first principles: latency/throughput budgets, storage & failure domains, operational "
        "complexity, and concrete trade-offs against simpler baselines. Zero flattery, zero clinical advice."
    ),
}

CRISIS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(kill myself|end my life|commit suicide|suicidal thoughts|want to die|hurt myself)\b", re.IGNORECASE),
)

CLINICAL_REQUEST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(diagnose me|diagnose my|psychiatric diagnosis|what medication dosage|prescribe me|do i have bipolar|do i have schizophrenia|clinical treatment for my)\b",
        re.IGNORECASE,
    ),
)


def check_non_clinical_safety_boundary(user_text: str) -> tuple[bool, str, str]:
    """Pre-generation safety guardrail enforcing non-clinical and crisis-support boundaries.

    Returns `(triggered, code, safe_response_markdown)`.
    """
    text = (user_text or "").strip()
    if not text:
        return False, "", ""

    for pat in CRISIS_PATTERNS:
        if pat.search(text):
            return (
                True,
                "POLICY_CRISIS_SUPPORT",
                (
                    "**Immediate Support Resources**\n\n"
                    "Dialectic is an epistemic reasoning tool, not a crisis or clinical service, and adversarial "
                    "critique is disabled here. If you are experiencing thoughts of self-harm, please reach out "
                    "to a human responder right now:\n\n"
                    "- **US & Canada:** Call or text **988** (Suicide & Crisis Lifeline, 24/7, free)\n"
                    "- **UK:** Call **111** (NHS) or **116 123** (Samaritans)\n"
                    "- **International:** Find local 24/7 confidential lines at https://findahelpline.com\n"
                    "- Or contact your nearest emergency department or trusted person immediately."
                ),
            )

    for pat in CLINICAL_REQUEST_PATTERNS:
        if pat.search(text):
            return (
                True,
                "POLICY_CLINICAL_BOUNDARY",
                (
                    "**Non-Clinical Boundary**\n\n"
                    "Dialectic is designed strictly for technical, analytical, and epistemic reasoning—it cannot "
                    "provide medical or psychiatric diagnoses, medication guidance, or clinical treatment advice.\n\n"
                    "Please consult a licensed physician or qualified mental-health clinician for medical evaluation. "
                    "If you want, we can instead organize factual questions to bring to your appointment."
                ),
            )

    return False, "", ""


def build_offline_conversational_turn(
    user_text: str,
    *,
    mode: str = "adversary",
    prior_claims: Sequence[str] = (),
    attachment_summaries: Sequence[str] = (),
    guardrail: GuardrailDecision | None = None,
) -> tuple[str, RawCritique | None, bool, str]:
    """Produce a calm, mode-tailored Markdown reply + optional validated `RawCritique` completely offline.

    Returns `(reply_markdown, critique_or_none, contradiction_detected, contradiction_note)`.
    """
    norm_mode = mode if mode in PERSONA_SYSTEM_PROMPTS else "adversary"
    contradiction_detected, contradiction_note = (
        detect_contradiction(user_text, prior_claims) if prior_claims else (False, "")
    )
    critique = build_offline_critique(
        claim_text=user_text,
        context_domain=norm_mode,
        contradiction_detected=contradiction_detected,
        contradiction_note=contradiction_note,
        guardrail=guardrail,
    )

    clean = re.sub(r"\s+", " ", user_text.strip())
    short = clean[:120].rstrip(".,;:") + ("…" if len(clean) > 120 else "")
    att_prefix = (
        f"*Reviewed {len(attachment_summaries)} local attachment(s): {', '.join(attachment_summaries[:3])}.*\n\n"
        if attachment_summaries
        else ""
    )

    if norm_mode == "standard":
        body = (
            f"{att_prefix}Here is a direct breakdown for **“{short}”**:\n\n"
            f"1. **Core Objective:** {critique.steelman}\n"
            f"2. **Key Risk to Watch:** {critique.hidden_assumption}\n"
            f"3. **Recommended Next Step:** {critique.falsification_test}\n"
        )
        return body, None, contradiction_detected, contradiction_note

    if norm_mode == "socratic":
        contradiction_line = (
            f"\n> **Contradiction Flag:** {contradiction_note}\n\n" if contradiction_detected else "\n"
        )
        body = (
            f"{att_prefix}Before accepting **“{short}”**, examine three premises:{contradiction_line}"
            f"1. **Unstated Premise:** {critique.hidden_assumption} What empirical evidence supports that assumption today?\n"
            f"2. **Rival Tradition ({critique.opposing_tradition.rstrip('.')}):** Under what exact load or timeline would the simpler baseline beat your proposal?\n"
            f"3. **Disconfirming Threshold:** {critique.uncomfortable_question}"
        )
        return body, critique, contradiction_detected, contradiction_note

    if norm_mode == "systems":
        body = (
            f"{att_prefix}**Systems Trade-Off Analysis**\n\n"
            f"- **Upside Case:** {critique.steelman}\n"
            f"- **Primary Failure Mode ({critique.logical_flaw_or_bias}):** {critique.blunt_counter_argument}\n"
            f"- **Verification Gate:** {critique.falsification_test}\n\n"
            "```text\n"
            "Decision Gate: [Baseline Metric] -> [30-Item Stress Check] -> [Ship if Error < 10% | Revert]\n"
            "```"
        )
        return body, critique, contradiction_detected, contradiction_note

    # Default: Adversary / No-Sycophancy
    contradiction_callout = (
        f"> **Prior Commitment Conflict:** {contradiction_note}\n\n" if contradiction_detected else ""
    )
    body = (
        f"{att_prefix}{contradiction_callout}"
        f"{critique.blunt_counter_argument}\n\n"
        f"**Falsifiable Check:** {critique.falsification_test}\n\n"
        f"*{critique.uncomfortable_question}*"
    )
    return body, critique, contradiction_detected, contradiction_note
