"""Tests for core/db.py SQLite schema, synthetic seeding, and CRUD operations."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from core.db import (
    add_trait_habit,
    get_connection,
    get_setting,
    init_db,
    insert_critique,
    insert_experiment_run,
    list_critiques,
    list_daily_logs,
    list_experiment_runs,
    list_roadmap_nodes,
    list_trait_habits,
    set_setting,
    toggle_trait_habit,
    update_roadmap_node_status,
    upsert_daily_log,
)


def test_init_db_creates_tables_and_idempotent_seeds(tmp_path: Path) -> None:
    db_file = tmp_path / "test_dialectic.db"
    anchor = date(2026, 12, 27)
    init_db(db_path=db_file, seed=True, anchor_date=anchor)
    # Second call must be idempotent and not duplicate seed rows.
    init_db(db_path=db_file, seed=True, anchor_date=anchor)

    with get_connection(db_file) as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {"critiques", "daily_logs", "trait_habits", "roadmap_nodes", "experiment_runs", "app_settings"} <= tables

    habits = list_trait_habits(db_path=db_file)
    assert len(habits) == 6

    nodes = list_roadmap_nodes(db_path=db_file)
    assert len(nodes) == 12
    assert len(list_roadmap_nodes(track="Systems", db_path=db_file)) == 6
    assert len(list_roadmap_nodes(track="AI/ML", db_path=db_file)) == 6
    for node in nodes:
        assert node["pros"]
        assert node["cons"]
        assert node["essential_skills"]
        assert node["mastery_artifact"]

    logs = list_daily_logs(db_path=db_file)
    assert len(logs) == 7
    assert logs[-1]["log_date"] == anchor.isoformat()


def test_habit_toggle_syncs_daily_consistency_score(tmp_path: Path) -> None:
    db_file = tmp_path / "habit_sync.db"
    anchor = date(2026, 12, 27)
    init_db(db_path=db_file, seed=True, anchor_date=anchor)

    habits = list_trait_habits(db_path=db_file)
    unchecked = next(h for h in habits if h["completed_today"] == 0)
    before_log = list_daily_logs(db_path=db_file)[-1]

    updated_habit = toggle_trait_habit(
        habit_id=unchecked["id"],
        completed=True,
        today_date=anchor.isoformat(),
        db_path=db_file,
    )
    assert updated_habit["completed_today"] == 1
    assert updated_habit["streak_days"] == unchecked["streak_days"] + 1

    after_log = list_daily_logs(db_path=db_file)[-1]
    assert after_log["habits_completed"] > before_log["habits_completed"]
    assert after_log["consistency_score"] > before_log["consistency_score"]

    new_id = add_trait_habit(
        title="Calibration Ledger Check",
        trait_category="Epistemic Humility",
        protocol="Record a numeric confidence interval before running benchmarks.",
        anti_sycophancy_cue="Did I commit to a number before seeing the result?",
        db_path=db_file,
    )
    assert new_id > 0
    assert len(list_trait_habits(db_path=db_file)) == 7


def test_critiques_experiment_runs_roadmap_and_settings_crud(tmp_path: Path) -> None:
    db_file = tmp_path / "crud.db"
    init_db(db_path=db_file, seed=True)

    set_setting("OLLAMA_HOST", "http://100.64.0.12:11434", db_path=db_file)
    assert get_setting("OLLAMA_HOST", db_path=db_file) == "http://100.64.0.12:11434"
    assert get_setting("MISSING_KEY", default="fallback", db_path=db_file) == "fallback"

    nodes = list_roadmap_nodes(db_path=db_file)
    locked_node = next(n for n in nodes if n["status"] == "locked")
    progressed = update_roadmap_node_status(locked_node["id"], "in_progress", db_path=db_file)
    assert progressed["status"] == "in_progress"

    critique_id = insert_critique(
        claim_text="We do not need automated tests for schema migrations.",
        critique_fields={
            "steelman": "Skipping migration tests avoids fixture boilerplate during early prototyping.",
            "hidden_assumption": "Assumes manual schema edits never corrupt existing local user databases.",
            "logical_flaw_or_bias": "Optimism bias",
            "opposing_tradition": "Defensive database engineering and repeatable migration testing.",
            "blunt_counter_argument": "One untested column rename silently bricks upgraded local SQLite files.",
            "falsification_test": "Run an upgrade test from v1 to v2 on populated fixture data and assert zero row loss.",
            "uncomfortable_question": "Are you ready to manually recover corrupted SQLite files when a migration fails?",
        },
        model_id="llama3.2:3b",
        context_domain="systems",
        energy_level="medium",
        contradiction_detected=True,
        contradiction_note="Conflicts with prior rule requiring migration tests.",
        is_offline_fallback=True,
        db_path=db_file,
    )
    assert critique_id > 0
    stored_critiques = list_critiques(limit=10, db_path=db_file)
    assert any(c["id"] == critique_id and c["contradiction_detected"] == 1 for c in stored_critiques)

    upserted = upsert_daily_log(
        log_date="2026-12-28",
        energy_level="low",
        focus_minutes=108,
        discomfort_rep_done=True,
        sleep_hours=7.0,
        habits_completed=6,
        habits_total=6,
        focus_target_minutes=180,
        notes="Low-energy day hitting full 60%-scaled target.",
        db_path=db_file,
    )
    assert upserted["consistency_score"] == 100.0

    run_id = insert_experiment_run(
        condition="full_dialectic",
        prompt_hash="a" * 64,
        schema_hash="b" * 64,
        model_id="dry-run-simulator-v1",
        seed=42,
        schema_validity_rate=1.0,
        sycophancy_pushback_rate=1.0,
        contradiction_f1=0.95,
        mean_latency_ms=1.25,
        metrics={"tp": 10, "fp": 1, "fn": 0},
        is_dry_run=True,
        db_path=db_file,
    )
    runs = list_experiment_runs(db_path=db_file)
    assert len(runs) == 1
    assert runs[0]["run_id"] == run_id
    assert runs[0]["prompt_hash"] == "a" * 64
    assert runs[0]["schema_hash"] == "b" * 64
    assert runs[0]["seed"] == 42
