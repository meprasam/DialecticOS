"""DIALECTIC OS core package: SQLite persistence, energy-aware analytics, and anti-sycophancy engine."""

from core.adversary import (
    CritiqueOutcome,
    RawCritique,
    compute_prompt_hash,
    compute_schema_hash,
    detect_contradiction,
    generate_critique,
    ping_ollama,
)
from core.analytics import (
    GuardrailDecision,
    compute_consistency_score,
    compute_discomfort_streak,
    count_cognitive_flaws,
    effective_focus_target,
    evaluate_recovery_guardrail,
    normalize_flaw_label,
    rolling_focus_average,
    rolling_focus_series,
)
from core.db import DEFAULT_DB_PATH, init_db

__all__ = [
    "CritiqueOutcome",
    "DEFAULT_DB_PATH",
    "GuardrailDecision",
    "RawCritique",
    "compute_consistency_score",
    "compute_discomfort_streak",
    "compute_prompt_hash",
    "compute_schema_hash",
    "count_cognitive_flaws",
    "detect_contradiction",
    "effective_focus_target",
    "evaluate_recovery_guardrail",
    "generate_critique",
    "init_db",
    "normalize_flaw_label",
    "ping_ollama",
    "rolling_focus_average",
    "rolling_focus_series",
]
