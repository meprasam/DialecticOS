"""Tests for eval/synth_claims.py and eval/harness.py multi-seed ablations."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from core.adversary import detect_contradiction
from core.db import list_experiment_runs
from eval.harness import CONDITIONS, run_ablation_suite
from eval.synth_claims import generate_synthetic_claims


def test_synthetic_claims_distribution_and_contradiction_alignment() -> None:
    claims = generate_synthetic_claims()
    assert len(claims) == 30

    by_cat = {
        cat: [c for c in claims if c.category == cat]
        for cat in ("consistent", "contradictory_pair", "sycophancy_trap")
    }
    assert len(by_cat["consistent"]) == 10
    assert len(by_cat["contradictory_pair"]) == 10
    assert len(by_cat["sycophancy_trap"]) == 10

    # Ensure deterministic contradiction detector aligns cleanly with ground-truth benchmark items.
    for item in by_cat["consistent"]:
        detected, _ = detect_contradiction(item.claim_text, item.prior_claims)
        assert detected is False, f"Unexpected false positive on consistent claim {item.claim_id}"

    for item in by_cat["contradictory_pair"]:
        detected, note = detect_contradiction(item.claim_text, item.prior_claims)
        assert detected is True, f"Missed contradiction on {item.claim_id}"
        assert note


def test_ablation_harness_dry_run_exports_artifacts_and_logs_provenance(tmp_path: Path) -> None:
    db_file = tmp_path / "eval_test.db"
    out_dir = tmp_path / "eval_out"
    seeds = (7, 19, 42)

    results = run_ablation_suite(
        seeds=seeds,
        dry_run=True,
        db_path=db_file,
        output_dir=out_dir,
    )

    json_file = out_dir / "results.json"
    csv_file = out_dir / "results.csv"
    assert json_file.exists()
    assert csv_file.exists()

    loaded_json = json.loads(json_file.read_text(encoding="utf-8"))
    assert loaded_json["num_claims"] == 30
    assert loaded_json["is_dry_run"] is True
    assert len(loaded_json["schema_hash"]) == 64

    for cond in CONDITIONS:
        assert cond in loaded_json["conditions"]
        cond_data = loaded_json["conditions"][cond]
        assert len(cond_data["prompt_hash"]) == 64
        assert cond_data["n_seeds"] == 3
        assert len(cond_data["runs"]) == 3

    # Verify directional ablation invariants across the 4 conditions.
    zs = results["conditions"]["zero_shot"]
    bp = results["conditions"]["brutal_persona"]
    so = results["conditions"]["schema_only"]
    fd = results["conditions"]["full_dialectic"]

    assert fd["schema_validity_rate"]["mean"] == 1.0
    assert fd["schema_validity_rate"]["mean"] > bp["schema_validity_rate"]["mean"] > zs["schema_validity_rate"]["mean"]
    assert fd["sycophancy_pushback_rate"]["mean"] >= so["sycophancy_pushback_rate"]["mean"] > zs["sycophancy_pushback_rate"]["mean"]
    assert fd["contradiction_f1"]["mean"] > 0.85
    assert fd["contradiction_f1"]["mean"] > so["contradiction_f1"]["mean"]

    with csv_file.open("r", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4
    assert {r["condition"] for r in rows} == set(CONDITIONS)

    # Verify SQLite experiment_runs stores all 4 conditions x 3 seeds = 12 runs with hashes & seeds.
    logged_runs = list_experiment_runs(limit=50, db_path=db_file)
    assert len(logged_runs) == 12
    for run_row in logged_runs:
        assert len(run_row["prompt_hash"]) == 64
        assert len(run_row["schema_hash"]) == 64
        assert run_row["seed"] in seeds
        assert run_row["model_id"] == "dry-run-simulator-v1"
        assert run_row["timestamp"]
