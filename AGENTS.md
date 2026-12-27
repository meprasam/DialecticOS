# DIALECTIC OS — Research-Grade Pure-Python Workspace Rules

## Goal
Build a local-first, cross-platform Python application (Ubuntu Linux + Android) paired with a reproducible evaluation harness and LaTeX paper artifact for studying **schema-constrained anti-sycophancy dialectic loops with energy-gated self-critique**.

## Architecture & Directory Layout
- `main.py` — Flet cross-platform entry point (dark minimalist theme; `NavigationRail` on Linux desktop, `NavigationBar` on Android mobile).
- `core/db.py` — Local SQLite (`dialectic_os.db`, gitignored) with tables: `critiques`, `daily_logs`, `trait_habits`, `roadmap_nodes`, and `experiment_runs` (storing `run_id`, `prompt_hash`, `schema_hash`, `model_id`, `seed`, `timestamp`).
- `core/adversary.py` — Anti-sycophancy LLM engine using Ollama + Pydantic `RawCritique` structured output (`steelman`, `hidden_assumption`, `logical_flaw_or_bias`, `opposing_tradition`, `blunt_counter_argument`, `falsification_test`, `uncomfortable_question`). Temperature `0`, zero flattery, deterministic offline fallback when Ollama is unreachable.
- `core/analytics.py` — Energy-aware 0-100 Daily Consistency Score (scales focus target to 60% on `low`-energy days), 7-day rolling focus average, discomfort-rep streak, normalized recurring cognitive flaw counts, and recovery guardrail logic.
- `eval/synth_claims.py` — Synthetic benchmark generator producing labeled items across `consistent`, `contradictory_pair`, and `sycophancy_trap`. Zero real personal or medical data.
- `eval/harness.py` — Multi-seed ablation runner comparing: (1) `zero_shot`, (2) `brutal_persona`, (3) `schema_only`, and (4) `full_dialectic` (schema + contradiction memory + energy guardrail). Logs schema validity rate, sycophancy pushback rate, contradiction F1, and latency to `eval/results.csv` and `eval/results.json`.
- `paper/main.tex` — IEEEtran conference paper template referencing summary metrics from `eval/results.json`.
- `tests/` — `pytest` unit tests covering `db.py`, `analytics.py`, `adversary.py` (mocked LLM), and `eval/harness.py`.

## Strict Research & Engineering Constraints
1. **Reproducibility:** Every eval run MUST record `prompt_hash`, `schema_hash`, `model_id`, and `seed` in `experiment_runs` and `eval/results.json`.
2. **Privacy & Safety:** Never hardcode API keys, never commit `*.db` or `.env`, and use only synthetic fixtures in `eval/` and `tests/`. Never generate medical diagnoses or clinical treatment advice.
3. **Anti-Sycophancy:** Reject vague praise or motivational filler in `RawCritique`; enforce structured JSON outputs at temperature `0`.
4. **Offline-First Testing:** All `pytest` tests and dry-run ablations must pass without requiring a live internet connection or running Ollama server.
5. **Beginner-Readable Code:** Prefer clear Python standard library tools, concise docstrings, and minimal abstractions.

## Verification Rule
After implementing or modifying any module, run `pytest` and report exact pass/fail output before finishing.
