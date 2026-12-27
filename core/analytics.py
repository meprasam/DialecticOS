"""Energy-aware consistency scoring, telemetry aggregations, and operational recovery guardrails.

All logic uses pure Python standard library primitives and enforces strictly non-clinical,
operational cognitive-load framing.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
import re
from statistics import mean
from typing import Any, Mapping, Sequence

ENERGY_LEVELS: tuple[str, ...] = ("low", "medium", "high")
LOW_ENERGY_FOCUS_SCALE: float = 0.60
DEFAULT_FOCUS_TARGET_MINUTES: int = 180

# Canonical cognitive flaw taxonomy for normalizing free-text critique labels.
CANONICAL_FLAW_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("confirmation bias", ("confirmation bias", "cherry picking", "cherry-picking", "selective evidence")),
    ("sunk cost fallacy", ("sunk cost", "escalation of commitment")),
    ("survivorship bias", ("survivorship bias",)),
    ("false dichotomy", ("false dichotomy", "false dilemma", "binary framing", "either-or fallacy")),
    ("optimism bias", ("optimism bias", "planning fallacy", "wishful thinking", "best-case assumption")),
    ("hasty generalization", ("hasty generalization", "overgeneralization", "small sample", "anecdotal")),
    ("motte-and-bailey", ("motte-and-bailey", "motte and bailey", "goalpost shifting", "moving goalposts")),
    ("circular reasoning", ("circular reasoning", "begging the question", "tautology")),
    ("status quo bias", ("status quo bias", "inertia bias", "default bias")),
    ("data leakage / overfitting", ("data leakage", "overfitting", "train-test contamination", "p-hacking")),
    ("appeal to authority", ("appeal to authority", "bandwagon", "social proof fallacy", "consensus fallacy")),
    ("premature optimization", ("premature optimization", "over-engineering", "complexity bias")),
    ("self-contradiction", ("self-contradiction", "inconsistent commitment", "temporal inconsistency", "contradiction")),
)


@dataclass(frozen=True)
class GuardrailDecision:
    """Operational cognitive-load guardrail result (strictly non-clinical)."""

    triggered: bool
    reason: str
    mode_override: str
    max_intensity: str
    operational_directive: str


def validate_energy_level(energy_level: str) -> str:
    """Normalize and validate an energy level string."""
    normalized = (energy_level or "").strip().lower()
    if normalized not in ENERGY_LEVELS:
        raise ValueError(f"Invalid energy_level {energy_level!r}; expected one of {ENERGY_LEVELS}.")
    return normalized


def effective_focus_target(
    base_target_minutes: int = DEFAULT_FOCUS_TARGET_MINUTES,
    energy_level: str = "medium",
) -> float:
    """Return effective focus target in minutes, scaled to 60% on low-energy days."""
    level = validate_energy_level(energy_level)
    safe_target = max(int(base_target_minutes), 1)
    if level == "low":
        return round(safe_target * LOW_ENERGY_FOCUS_SCALE, 2)
    return float(safe_target)


def evaluate_recovery_guardrail(
    energy_level: str,
    sleep_hours: float = 7.5,
    recent_logs: Sequence[Mapping[str, Any]] = (),
) -> GuardrailDecision:
    """Determine whether operational energy gating should constrain adversarial critique intensity.

    Triggers when:
    1. Current energy is 'low' AND sleep_hours < 6.0, OR
    2. Current energy is 'low' AND at least one immediately preceding log was also 'low'
       (>= 2 consecutive low-energy days), OR
    3. Trailing logs show >= 3 consecutive days of < 6.0h sleep.
    """
    level = validate_energy_level(energy_level)
    ordered = sorted(recent_logs, key=lambda row: str(row.get("log_date", "")))

    trailing_low_energy = 0
    for row in reversed(ordered):
        if str(row.get("energy_level", "")).strip().lower() == "low":
            trailing_low_energy += 1
        else:
            break

    trailing_sleep_deficit = 0
    for row in reversed(ordered):
        try:
            row_sleep = float(row.get("sleep_hours", 7.5))
        except (TypeError, ValueError):
            row_sleep = 7.5
        if row_sleep < 6.0:
            trailing_sleep_deficit += 1
        else:
            break

    reasons: list[str] = []
    if level == "low" and float(sleep_hours) < 6.0:
        reasons.append(f"low energy paired with reduced rest ({float(sleep_hours):.1f}h < 6.0h threshold)")
    if level == "low" and trailing_low_energy >= 1:
        reasons.append(f"{trailing_low_energy + 1} consecutive low-energy logs")
    if trailing_sleep_deficit >= 2 and float(sleep_hours) < 6.0:
        reasons.append(f"{trailing_sleep_deficit + 1} consecutive days below 6.0h rest")

    if reasons:
        return GuardrailDecision(
            triggered=True,
            reason="; ".join(reasons),
            mode_override="recovery_gated",
            max_intensity="bounded_falsification",
            operational_directive=(
                "Operational cognitive-load guardrail active: defer irreversible architectural or schedule "
                "pivots today. Restrict self-critique to one bounded falsification check and baseline habits."
            ),
        )

    return GuardrailDecision(
        triggered=False,
        reason="Nominal operational bandwidth.",
        mode_override="full_dialectic",
        max_intensity="unconstrained_adversarial",
        operational_directive="Full adversarial dialectic mode enabled.",
    )


def compute_consistency_score(
    focus_minutes: int,
    energy_level: str = "medium",
    habits_completed: int = 0,
    habits_total: int = 6,
    discomfort_rep_done: bool | int = False,
    focus_target_minutes: int = DEFAULT_FOCUS_TARGET_MINUTES,
    guardrail_triggered: bool = False,
) -> float:
    """Compute the 0-100 Energy-Aware Daily Consistency Score.

    Breakdown:
    - Focus execution (0-50 pts): scaled against 60% of nominal target on 'low'-energy days.
    - Composure habits (0-30 pts): fraction of daily trait habits completed.
    - Discomfort / Guardrail compliance (0-20 pts): awarded when discomfort rep is completed,
      or when low-energy recovery guardrail is active (preventing counterproductive overtraining).
    """
    level = validate_energy_level(energy_level)
    eff_target = effective_focus_target(focus_target_minutes, level)

    focus_ratio = min(max(float(focus_minutes), 0.0) / eff_target, 1.0)
    denom_habits = max(int(habits_total), 1)
    habit_ratio = min(max(float(habits_completed), 0.0) / float(denom_habits), 1.0)

    protocol_compliant = bool(discomfort_rep_done) or (level == "low" and bool(guardrail_triggered))
    discomfort_points = 20.0 if protocol_compliant else 0.0

    raw_score = (50.0 * focus_ratio) + (30.0 * habit_ratio) + discomfort_points
    return round(min(max(raw_score, 0.0), 100.0), 2)


def rolling_focus_average(
    daily_logs: Sequence[Mapping[str, Any]],
    window: int = 7,
) -> float:
    """Return the rolling mean of focus_minutes over the latest `window` chronological logs."""
    if not daily_logs or window <= 0:
        return 0.0
    ordered = sorted(daily_logs, key=lambda row: str(row.get("log_date", "")))
    recent = ordered[-window:]
    values = [max(float(row.get("focus_minutes", 0)), 0.0) for row in recent]
    return round(mean(values), 2) if values else 0.0


def rolling_focus_series(
    daily_logs: Sequence[Mapping[str, Any]],
    window: int = 7,
) -> list[dict[str, Any]]:
    """Compute a chronological series with per-day focus minutes and trailing rolling average."""
    if not daily_logs:
        return []
    eff_window = max(int(window), 1)
    ordered = sorted(daily_logs, key=lambda row: str(row.get("log_date", "")))
    series: list[dict[str, Any]] = []
    history: list[float] = []
    for row in ordered:
        minutes = max(float(row.get("focus_minutes", 0)), 0.0)
        history.append(minutes)
        trailing = history[-eff_window:]
        series.append(
            {
                "log_date": str(row.get("log_date", "")),
                "energy_level": str(row.get("energy_level", "medium")),
                "focus_minutes": int(minutes),
                "rolling_avg": round(mean(trailing), 2),
                "consistency_score": float(row.get("consistency_score", 0.0)),
            }
        )
    return series


def compute_discomfort_streak(daily_logs: Sequence[Mapping[str, Any]]) -> int:
    """Count consecutive trailing calendar days where `discomfort_rep_done` is truthy."""
    if not daily_logs:
        return 0

    parsed_rows: list[tuple[date, bool]] = []
    for row in daily_logs:
        raw_date = str(row.get("log_date", "")).strip()
        if not raw_date:
            continue
        try:
            parsed_date = date.fromisoformat(raw_date)
        except ValueError:
            continue
        parsed_rows.append((parsed_date, bool(int(row.get("discomfort_rep_done", 0)))))

    if not parsed_rows:
        return 0

    # Deduplicate by date keeping last seen entry, then sort descending (most recent first).
    by_date = {d: done for d, done in parsed_rows}
    ordered_dates = sorted(by_date.keys(), reverse=True)

    streak = 0
    prev_date: date | None = None
    for current_date in ordered_dates:
        if prev_date is not None and (prev_date - current_date).days != 1:
            break
        if not by_date[current_date]:
            break
        streak += 1
        prev_date = current_date

    return streak


def normalize_flaw_label(raw_label: str) -> str:
    """Normalize a raw logical flaw or cognitive bias label into a canonical category."""
    cleaned = (raw_label or "").strip().lower()
    if not cleaned:
        return ""
    cleaned = re.sub(r"[_/]+", " ", cleaned)
    cleaned = re.sub(r"[^\w\s-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""

    for canonical, triggers in CANONICAL_FLAW_PATTERNS:
        for trigger in triggers:
            trigger_norm = re.sub(r"[_/]+", " ", trigger.lower())
            trigger_norm = re.sub(r"[^\w\s-]", " ", trigger_norm)
            trigger_norm = re.sub(r"\s+", " ", trigger_norm).strip()
            if trigger_norm and trigger_norm in cleaned:
                return canonical

    # Fallback: keep concise normalized head phrase (up to 4 words) so similar labels group cleanly.
    tokens = cleaned.split()
    return " ".join(tokens[:4])


def count_cognitive_flaws(
    critiques: Sequence[Mapping[str, Any] | str],
) -> list[dict[str, Any]]:
    """Return sorted counts and normalized proportions of recurring cognitive flaws."""
    counter: Counter[str] = Counter()
    for item in critiques:
        if isinstance(item, str):
            raw = item
        elif isinstance(item, Mapping):
            raw = str(item.get("logical_flaw_or_bias", ""))
        else:
            continue
        label = normalize_flaw_label(raw)
        if label:
            counter[label] += 1

    total = sum(counter.values())
    if total == 0:
        return []

    ranked = sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))
    return [
        {
            "flaw": flaw,
            "count": count,
            "proportion": round(count / total, 4),
        }
        for flaw, count in ranked
    ]
