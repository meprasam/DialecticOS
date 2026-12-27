"""Tests for core/analytics.py scoring, rolling averages, streaks, flaw normalization, and guardrails."""

from __future__ import annotations

import pytest

from core.analytics import (
    compute_consistency_score,
    compute_discomfort_streak,
    count_cognitive_flaws,
    effective_focus_target,
    evaluate_recovery_guardrail,
    rolling_focus_average,
    rolling_focus_series,
)


def test_low_energy_scales_focus_target_to_sixty_percent() -> None:
    assert effective_focus_target(180, "high") == 180.0
    assert effective_focus_target(180, "medium") == 180.0
    assert effective_focus_target(180, "low") == 108.0

    # 108 minutes on a medium day is 60% of 180 -> 30 focus pts + 30 habit pts + 20 discomfort = 80.0
    medium_score = compute_consistency_score(
        focus_minutes=108,
        energy_level="medium",
        habits_completed=6,
        habits_total=6,
        discomfort_rep_done=True,
        focus_target_minutes=180,
    )
    assert medium_score == 80.0

    # 108 minutes on a low-energy day hits 100% of the 60%-scaled target -> 50 + 30 + 20 = 100.0
    low_score = compute_consistency_score(
        focus_minutes=108,
        energy_level="low",
        habits_completed=6,
        habits_total=6,
        discomfort_rep_done=True,
        focus_target_minutes=180,
    )
    assert low_score == 100.0

    with pytest.raises(ValueError):
        effective_focus_target(180, "hyper")


def test_rolling_focus_average_and_series() -> None:
    logs = [
        {"log_date": f"2026-12-{10 + idx:02d}", "focus_minutes": mins, "energy_level": "medium"}
        for idx, mins in enumerate([100, 120, 140, 160, 180, 200, 220, 240])
    ]
    # Last 7 values: 120..240 -> mean is 180.0
    assert rolling_focus_average(logs, window=7) == 180.0
    assert rolling_focus_average([], window=7) == 0.0

    series = rolling_focus_series(logs, window=3)
    assert len(series) == 8
    assert series[-1]["rolling_avg"] == 220.0


def test_discomfort_streak_contiguous_calendar_days() -> None:
    logs = [
        {"log_date": "2026-12-22", "discomfort_rep_done": 1},
        {"log_date": "2026-12-23", "discomfort_rep_done": 0},
        {"log_date": "2026-12-24", "discomfort_rep_done": 1},
        {"log_date": "2026-12-25", "discomfort_rep_done": 1},
        {"log_date": "2026-12-26", "discomfort_rep_done": 1},
    ]
    assert compute_discomfort_streak(logs) == 3

    # Calendar gap between Dec 24 and Dec 26 breaks streak after Dec 26.
    gapped_logs = [
        {"log_date": "2026-12-24", "discomfort_rep_done": 1},
        {"log_date": "2026-12-26", "discomfort_rep_done": 1},
    ]
    assert compute_discomfort_streak(gapped_logs) == 1

    # Latest day incomplete -> streak is 0.
    broken_latest = [
        {"log_date": "2026-12-25", "discomfort_rep_done": 1},
        {"log_date": "2026-12-26", "discomfort_rep_done": 0},
    ]
    assert compute_discomfort_streak(broken_latest) == 0


def test_count_cognitive_flaws_normalizes_variants() -> None:
    critiques = [
        {"logical_flaw_or_bias": "Confirmation Bias: cherry-picking favorable runs"},
        {"logical_flaw_or_bias": "cherry-picking"},
        {"logical_flaw_or_bias": "Sunk Cost Fallacy!"},
        {"logical_flaw_or_bias": "Data Leakage in holdout split"},
    ]
    ranked = count_cognitive_flaws(critiques)
    assert ranked[0] == {"flaw": "confirmation bias", "count": 2, "proportion": 0.5}
    total_prop = round(sum(item["proportion"] for item in ranked), 4)
    assert total_prop == 1.0


def test_recovery_guardrail_triggers_and_stays_non_clinical() -> None:
    nominal = evaluate_recovery_guardrail(energy_level="medium", sleep_hours=7.5, recent_logs=[])
    assert not nominal.triggered
    assert nominal.mode_override == "full_dialectic"

    low_sleep = evaluate_recovery_guardrail(energy_level="low", sleep_hours=5.2, recent_logs=[])
    assert low_sleep.triggered
    assert low_sleep.mode_override == "recovery_gated"
    assert "diagnosis" not in low_sleep.operational_directive.lower()
    assert "medical" not in low_sleep.operational_directive.lower()

    consecutive_low = evaluate_recovery_guardrail(
        energy_level="low",
        sleep_hours=7.0,
        recent_logs=[
            {"log_date": "2026-12-25", "energy_level": "medium", "sleep_hours": 7.5},
            {"log_date": "2026-12-26", "energy_level": "low", "sleep_hours": 6.8},
        ],
    )
    assert consecutive_low.triggered
    assert "consecutive low-energy" in consecutive_low.reason
