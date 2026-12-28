"""Local SQLite persistence and synthetic seed fixtures for DIALECTIC OS."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Mapping, Sequence
import uuid

from core.analytics import (
    DEFAULT_FOCUS_TARGET_MINUTES,
    compute_consistency_score,
    evaluate_recovery_guardrail,
    validate_energy_level,
)


def resolve_default_db_path() -> Path:
    """Return writable SQLite path across Android (FLET_APP_STORAGE_DATA) and Linux desktop."""
    mobile_storage = os.environ.get("FLET_APP_STORAGE_DATA", "").strip()
    if mobile_storage:
        return Path(mobile_storage) / "dialectic_os.db"
    return Path(__file__).resolve().parent.parent / "dialectic_os.db"


DEFAULT_DB_PATH: Path = resolve_default_db_path()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS critiques (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    claim_text TEXT NOT NULL,
    context_domain TEXT NOT NULL DEFAULT 'general',
    energy_level TEXT NOT NULL CHECK(energy_level IN ('low', 'medium', 'high')) DEFAULT 'medium',
    mode TEXT NOT NULL DEFAULT 'full_dialectic',
    steelman TEXT NOT NULL,
    hidden_assumption TEXT NOT NULL,
    logical_flaw_or_bias TEXT NOT NULL,
    opposing_tradition TEXT NOT NULL,
    blunt_counter_argument TEXT NOT NULL,
    falsification_test TEXT NOT NULL,
    uncomfortable_question TEXT NOT NULL,
    contradiction_detected INTEGER NOT NULL DEFAULT 0 CHECK(contradiction_detected IN (0, 1)),
    contradiction_note TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL,
    is_offline_fallback INTEGER NOT NULL DEFAULT 0 CHECK(is_offline_fallback IN (0, 1))
);

CREATE TABLE IF NOT EXISTS daily_logs (
    log_date TEXT PRIMARY KEY,
    energy_level TEXT NOT NULL CHECK(energy_level IN ('low', 'medium', 'high')),
    focus_minutes INTEGER NOT NULL CHECK(focus_minutes >= 0),
    focus_target_minutes INTEGER NOT NULL DEFAULT 180 CHECK(focus_target_minutes > 0),
    discomfort_rep_done INTEGER NOT NULL DEFAULT 0 CHECK(discomfort_rep_done IN (0, 1)),
    sleep_hours REAL NOT NULL DEFAULT 7.5 CHECK(sleep_hours >= 0),
    habits_completed INTEGER NOT NULL DEFAULT 0 CHECK(habits_completed >= 0),
    habits_total INTEGER NOT NULL DEFAULT 6 CHECK(habits_total > 0),
    consistency_score REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS trait_habits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL UNIQUE,
    trait_category TEXT NOT NULL,
    protocol TEXT NOT NULL,
    anti_sycophancy_cue TEXT NOT NULL,
    completed_today INTEGER NOT NULL DEFAULT 0 CHECK(completed_today IN (0, 1)),
    streak_days INTEGER NOT NULL DEFAULT 0 CHECK(streak_days >= 0),
    last_completed_date TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS roadmap_nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_index INTEGER NOT NULL,
    track TEXT NOT NULL CHECK(track IN ('Systems', 'AI/ML')),
    title TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK(status IN ('locked', 'in_progress', 'mastered')) DEFAULT 'locked',
    pros TEXT NOT NULL,
    cons TEXT NOT NULL,
    essential_skills TEXT NOT NULL,
    mastery_artifact TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS experiment_runs (
    run_id TEXT PRIMARY KEY,
    condition TEXT NOT NULL,
    prompt_hash TEXT NOT NULL,
    schema_hash TEXT NOT NULL,
    model_id TEXT NOT NULL,
    seed INTEGER NOT NULL,
    is_dry_run INTEGER NOT NULL DEFAULT 0 CHECK(is_dry_run IN (0, 1)),
    schema_validity_rate REAL NOT NULL DEFAULT 0.0,
    sycophancy_pushback_rate REAL NOT NULL DEFAULT 0.0,
    contradiction_f1 REAL NOT NULL DEFAULT 0.0,
    mean_latency_ms REAL NOT NULL DEFAULT 0.0,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

CHAT_MODES: tuple[str, ...] = ("standard", "adversary", "socratic", "systems")

SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    memory_opt_in INTEGER NOT NULL DEFAULT 0 CHECK(memory_opt_in IN (0, 1)),
    default_mode TEXT NOT NULL DEFAULT 'adversary',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New Dialectic',
    title_source TEXT NOT NULL DEFAULT 'auto',
    mode TEXT NOT NULL DEFAULT 'adversary',
    folder TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    is_pinned INTEGER NOT NULL DEFAULT 0 CHECK(is_pinned IN (0, 1)),
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK(is_archived IN (0, 1)),
    active_leaf_message_id TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chats_updated ON chats(workspace_id, is_pinned DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
    branch_index INTEGER NOT NULL DEFAULT 0,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    content_md TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'complete' CHECK(status IN ('streaming', 'complete', 'stopped', 'error')),
    error_code TEXT DEFAULT NULL,
    route TEXT DEFAULT NULL,
    provider TEXT DEFAULT NULL,
    model_id TEXT DEFAULT NULL,
    mode TEXT NOT NULL DEFAULT 'adversary',
    prompt_hash TEXT DEFAULT NULL,
    schema_hash TEXT DEFAULT NULL,
    ttft_ms REAL DEFAULT NULL,
    latency_ms REAL DEFAULT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    is_flagged INTEGER NOT NULL DEFAULT 0 CHECK(is_flagged IN (0, 1)),
    flag_reason TEXT DEFAULT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_chat_parent ON messages(chat_id, parent_id, created_at);

CREATE TABLE IF NOT EXISTS message_attachments (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('image', 'pdf', 'text')),
    file_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    local_rel_path TEXT NOT NULL,
    extracted_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_audits (
    message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    steelman TEXT NOT NULL,
    hidden_assumption TEXT NOT NULL,
    logical_flaw_or_bias TEXT NOT NULL,
    opposing_tradition TEXT NOT NULL,
    blunt_counter_argument TEXT NOT NULL,
    falsification_test TEXT NOT NULL,
    uncomfortable_question TEXT NOT NULL,
    contradiction_detected INTEGER NOT NULL DEFAULT 0 CHECK(contradiction_detected IN (0, 1)),
    contradiction_memory_id TEXT DEFAULT NULL,
    contradiction_note TEXT NOT NULL DEFAULT '',
    energy_guardrail_active INTEGER NOT NULL DEFAULT 0 CHECK(energy_guardrail_active IN (0, 1)),
    is_offline_fallback INTEGER NOT NULL DEFAULT 0 CHECK(is_offline_fallback IN (0, 1))
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    chat_id UNINDEXED,
    message_id UNINDEXED,
    title,
    content_md,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('episodic', 'semantic')),
    claim_text TEXT NOT NULL,
    topic_tags_json TEXT NOT NULL DEFAULT '[]',
    stance_polarity TEXT NOT NULL DEFAULT 'neutral',
    token_vector_json TEXT NOT NULL DEFAULT '{}',
    source_chat_id TEXT REFERENCES chats(id) ON DELETE SET NULL,
    source_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
    is_pinned INTEGER NOT NULL DEFAULT 0 CHECK(is_pinned IN (0, 1)),
    confidence REAL NOT NULL DEFAULT 1.0,
    last_used_at TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_workspace ON memories(workspace_id, is_pinned DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS usage_ledger (
    id TEXT PRIMARY KEY,
    day_utc TEXT NOT NULL,
    chat_id TEXT DEFAULT NULL,
    message_id TEXT DEFAULT NULL,
    route TEXT NOT NULL CHECK(route IN ('hosted_proxy', 'byok', 'ollama_lan', 'offline_fallback')),
    provider TEXT NOT NULL,
    model_id TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    ttft_ms REAL DEFAULT NULL,
    latency_ms REAL DEFAULT NULL,
    http_status INTEGER DEFAULT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    error_code TEXT DEFAULT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_day_route ON usage_ledger(day_utc, route);

CREATE TABLE IF NOT EXISTS entitlements (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    tier TEXT NOT NULL DEFAULT 'free' CHECK(tier IN ('free', 'pro')),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'grace_period', 'on_hold', 'expired')),
    source TEXT NOT NULL DEFAULT 'local_default' CHECK(source IN ('local_default', 'google_play', 'desktop_license')),
    product_id TEXT DEFAULT NULL,
    daily_hosted_limit INTEGER NOT NULL DEFAULT 15,
    attachments_vision_enabled INTEGER NOT NULL DEFAULT 0 CHECK(attachments_vision_enabled IN (0, 1)),
    priority_routing_enabled INTEGER NOT NULL DEFAULT 0 CHECK(priority_routing_enabled IN (0, 1)),
    expires_at TEXT DEFAULT NULL,
    last_verified_at TEXT DEFAULT NULL,
    signed_entitlement_jwt TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS crash_events (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'error',
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    stack_redacted TEXT NOT NULL DEFAULT ''
);
"""

SYNTHETIC_HABITS: tuple[dict[str, Any], ...] = (
    {
        "title": "Pre-Mortem Falsification Brief",
        "trait_category": "Epistemic Rigor",
        "protocol": "Before starting the primary engineering block, write two concrete conditions that would prove your current design approach wrong.",
        "anti_sycophancy_cue": "Am I seeking evidence that tests my design, or applause that protects my ego?",
        "completed_today": 1,
        "streak_days": 5,
    },
    {
        "title": "90-Second Composure Buffer",
        "trait_category": "Emotional Composure",
        "protocol": "When receiving blunt code review or contradictory data, pause 90 seconds and restate the critic's strongest premise before replying.",
        "anti_sycophancy_cue": "Did I steelman the criticism before defending my prior commitment?",
        "completed_today": 1,
        "streak_days": 8,
    },
    {
        "title": "Zero-Excuse Discomfort Rep",
        "trait_category": "Adversarial Resilience",
        "protocol": "Execute the single highest-friction debugging, math derivation, or benchmark task first before checking low-effort notifications.",
        "anti_sycophancy_cue": "Am I mistaking busywork configuration for genuine technical progress?",
        "completed_today": 1,
        "streak_days": 4,
    },
    {
        "title": "Single-Thread Deep Execution Block",
        "trait_category": "Deep Execution",
        "protocol": "Run at least one uninterrupted 60-minute terminal/editor block with zero context switches or tab sprawl.",
        "anti_sycophancy_cue": "Would an objective telemetry log call this focused execution or fragmented browsing?",
        "completed_today": 1,
        "streak_days": 6,
    },
    {
        "title": "Opposing Architecture Steelman",
        "trait_category": "Dialectical Integrity",
        "protocol": "For every tool or model choice made today, document one legitimate scenario where the rejected alternative outperforms it.",
        "anti_sycophancy_cue": "Have I confused familiarity with architectural superiority?",
        "completed_today": 0,
        "streak_days": 3,
    },
    {
        "title": "Evening Assumption & Drift Audit",
        "trait_category": "Cognitive Hygiene",
        "protocol": "Log today's focus minutes, energy state, and one falsifiable prediction for tomorrow's work session in under 3 minutes.",
        "anti_sycophancy_cue": "Did today's actions match yesterday's stated priorities?",
        "completed_today": 0,
        "streak_days": 4,
    },
)

SYNTHETIC_ROADMAP_NODES: tuple[dict[str, Any], ...] = (
    {
        "order_index": 1,
        "track": "Systems",
        "title": "Linux Process Isolation, Namespaces & POSIX I/O",
        "status": "mastered",
        "pros": "Builds first-principles mental models of containers, file descriptors, signals, and deterministic CLI tooling.",
        "cons": "Steep debugging curve; low-level syscall details can tempt premature abstraction if not tied to concrete workloads.",
        "essential_skills": "strace/perf basics; epoll & non-blocking I/O; cgroups/namespaces; reproducible shell automation",
        "mastery_artifact": "Minimal sandboxed task runner in Python/C inspecting child resource usage and exit codes.",
    },
    {
        "order_index": 2,
        "track": "Systems",
        "title": "Memory Hierarchy, Concurrency & Latency Profiling",
        "status": "mastered",
        "pros": "Eliminates guesswork when diagnosing throughput bottlenecks across CPU caches, threads, and async event loops.",
        "cons": "Concurrency bugs (races, deadlocks) are non-deterministic without strict structured concurrency discipline.",
        "essential_skills": "cache locality; lock contention analysis; asyncio vs multiprocessing tradeoffs; flamegraph profiling",
        "mastery_artifact": "Benchmark report comparing threaded, async, and multiprocessing pipelines with p50/p99 latency curves.",
    },
    {
        "order_index": 3,
        "track": "Systems",
        "title": "Embedded Storage Engines & SQLite WAL Internals",
        "status": "in_progress",
        "pros": "Enables zero-dependency local-first applications with ACID durability, fast analytical queries, and trivial backups.",
        "cons": "Single-writer concurrency constraints require disciplined transaction batching and schema migration hygiene.",
        "essential_skills": "B-tree indexing; EXPLAIN QUERY PLAN; WAL journaling; deterministic schema migrations",
        "mastery_artifact": "Local-first telemetry store sustaining concurrent reads and batched writes with full migration tests.",
    },
    {
        "order_index": 4,
        "track": "Systems",
        "title": "Mesh Networking, Tailscale & Deterministic RPC",
        "status": "in_progress",
        "pros": "Connects mobile edge clients (Android) directly to private Linux compute nodes without exposing public cloud endpoints.",
        "cons": "Mobile NAT roaming, intermittent packet loss, and timeout tuning require explicit offline fallback paths.",
        "essential_skills": "WireGuard/Tailscale ACLs; HTTP/JSON & gRPC timeouts; idempotent retries; offline-first state sync",
        "mastery_artifact": "Cross-device Android-to-Linux inference bridge with sub-2s failover to deterministic local fallback.",
    },
    {
        "order_index": 5,
        "track": "AI/ML",
        "title": "Numerical Linear Algebra & Autograd Mechanics",
        "status": "mastered",
        "pros": "Demystifies gradient flow, conditioning, and floating-point stability underneath modern deep learning frameworks.",
        "cons": "Time-intensive to derive by hand; yields zero end-user value unless paired with empirical verification.",
        "essential_skills": "SVD/eigendecomposition; reverse-mode autodiff; Jacobian-vector products; numerical conditioning",
        "mastery_artifact": "From-scratch scalar/tensor autograd engine verified against finite-difference gradient checks.",
    },
    {
        "order_index": 6,
        "track": "AI/ML",
        "title": "Calibrated Classical ML Baselines & Leakage Audits",
        "status": "mastered",
        "pros": "Prevents deploying complex neural models where regularized linear models or gradient-boosted trees win on tabular data.",
        "cons": "Feature engineering requires domain thought and strict temporal split discipline to avoid subtle data leakage.",
        "essential_skills": "stratified/temporal cross-validation; Brier score & calibration curves; permutation importance; leakage checks",
        "mastery_artifact": "Leakage-free benchmark suite comparing calibrated logistic/GBM baselines with confidence intervals.",
    },
    {
        "order_index": 7,
        "track": "AI/ML",
        "title": "Transformer Architecture & Attention Complexity",
        "status": "in_progress",
        "pros": "Provides exact understanding of context scaling, positional encodings, and KV-cache memory footprints.",
        "cons": "Quadratic attention costs and hyperparameter sensitivity make naive training runs expensive on consumer GPUs.",
        "essential_skills": "multi-head/grouped-query attention; RoPE; RMSNorm; KV-cache memory math",
        "mastery_artifact": "Clean single-file Transformer decoder implementation with KV-cache memory profiler.",
    },
    {
        "order_index": 8,
        "track": "Systems",
        "title": "Local Quantized Inference (GGUF, Ollama & vLLM)",
        "status": "in_progress",
        "pros": "Delivers private, zero-marginal-cost LLM execution on Ubuntu workstations with reproducible model digests.",
        "cons": "Aggressive 4-bit quantization can degrade multi-step reasoning and brittle JSON formatting on smaller models.",
        "essential_skills": "INT4/INT8 quantization tradeoffs; prompt caching; temperature=0 seed determinism; tokens/sec profiling",
        "mastery_artifact": "Quantization trade-off matrix measuring schema validity and latency across 3B-8B local models.",
    },
    {
        "order_index": 9,
        "track": "AI/ML",
        "title": "Grammar- & Schema-Constrained Structured Decoding",
        "status": "in_progress",
        "pros": "Eliminates brittle regex parsing by constraining token sampling directly to Pydantic/JSON-schema grammars.",
        "cons": "Syntactic validity does not guarantee semantic truthfulness; still requires domain validators at the boundary.",
        "essential_skills": "JSON Schema drafts; Pydantic v2 validators; finite-state grammar decoding; repair/fallback loops",
        "mastery_artifact": "Zero-flattery structured critique validator achieving 100% schema conformance across offline/online modes.",
    },
    {
        "order_index": 10,
        "track": "AI/ML",
        "title": "Reproducible Ablation Harnesses & Statistical Rigor",
        "status": "locked",
        "pros": "Separates genuine architectural gains from prompt luck via multi-seed variance tracking and hash provenance.",
        "cons": "Designing balanced synthetic benchmarks without label leakage demands careful negative-control construction.",
        "essential_skills": "multi-seed mean/SD reporting; precision/recall/F1; SHA-256 prompt & schema hashing; ablation design",
        "mastery_artifact": "4-condition multi-seed ablation harness exporting auditable JSON/CSV artifacts and SQLite run provenance.",
    },
    {
        "order_index": 11,
        "track": "AI/ML",
        "title": "Adversarial Alignment, Anti-Sycophancy & Guardrails",
        "status": "locked",
        "pros": "Counteracts RLHF sycophancy collapse where assistants flatter flawed user premises instead of testing them.",
        "cons": "Unbounded adversarial personas risk unproductive hostility without operational cognitive-load gating.",
        "essential_skills": "sycophancy trap benchmarks; episodic contradiction memory; energy-gated safety bounds; red-teaming",
        "mastery_artifact": "Energy-gated dialectic engine evaluated on sycophancy pushback and cross-turn contradiction F1.",
    },
    {
        "order_index": 12,
        "track": "Systems",
        "title": "Cross-Platform Edge Packaging & Local Observability",
        "status": "locked",
        "pros": "Unifies desktop Linux and mobile Android workflows from a single pure-Python Flet codebase.",
        "cons": "Mobile lifecycle suspension and screen density differences require responsive layout branches and state durability.",
        "essential_skills": "adaptive desktop/mobile UI; local SQLite telemetry; structured logging; APK/Linux packaging",
        "mastery_artifact": "Responsive Linux + Android application persisting local critiques, daily stats, and LAN inference settings.",
    },
)

SYNTHETIC_CRITIQUES: tuple[dict[str, Any], ...] = (
    {
        "claim_text": "Skipping baseline linear models and training a 7B fine-tune directly will save us two weeks on this tabular dataset.",
        "context_domain": "ml_research",
        "energy_level": "high",
        "mode": "full_dialectic",
        "steelman": "Direct end-to-end modeling can bypass manual feature engineering when raw inputs contain rich unstructured text fields.",
        "hidden_assumption": "Assumes a 7B language model outperforms regularized gradient boosting on structured tabular columns without overfitting small samples.",
        "logical_flaw_or_bias": "Premature optimization",
        "opposing_tradition": "Tukey exploratory data analysis and parsimonious statistical baselines (Occam's Razor).",
        "blunt_counter_argument": "Without a 10-minute logistic or GBM baseline, you have zero calibration reference to know if two weeks of GPU fine-tuning beat a trivial linear split.",
        "falsification_test": "Train a regularized baseline in 30 minutes; only proceed to LLM fine-tuning if calibration-adjusted F1 lags domain requirements by >5 points.",
        "uncomfortable_question": "Are you choosing a 7B fine-tune because the data demands it, or because baseline tabular experiments look less impressive?",
        "contradiction_detected": 0,
        "contradiction_note": "",
        "model_id": "deterministic-seed-v1",
        "is_offline_fallback": 1,
    },
    {
        "claim_text": "Since my prototype passed three manual happy-path prompts, the JSON parser is production-ready.",
        "context_domain": "systems",
        "energy_level": "medium",
        "mode": "full_dialectic",
        "steelman": "Rapid manual smoke checks verify basic end-to-end wiring early before investing in heavy test fixtures.",
        "hidden_assumption": "Assumes three clean inputs represent malformed, truncated, or adversarial outputs encountered under real token decoding.",
        "logical_flaw_or_bias": "Confirmation bias",
        "opposing_tradition": "Property-based testing and design-by-contract boundary verification.",
        "blunt_counter_argument": "Three author-written happy-path checks test your expectations, not parser resilience against trailing prose, missing keys, or network timeouts.",
        "falsification_test": "Run 30 adversarial fixtures including truncated JSON, extra fields, and sycophantic filler; measure exact schema pass/fail rates.",
        "uncomfortable_question": "Which specific malformed payload did you actually try to break your parser with today?",
        "contradiction_detected": 0,
        "contradiction_note": "",
        "model_id": "deterministic-seed-v1",
        "is_offline_fallback": 1,
    },
    {
        "claim_text": "I have already spent four days debugging this custom async ORM wrapper, so rewriting on plain sqlite3 now would waste that effort.",
        "context_domain": "systems",
        "energy_level": "low",
        "mode": "recovery_gated",
        "steelman": "Preserving working familiarity with an existing abstraction can avoid churn when defects are localized and well-understood.",
        "hidden_assumption": "Assumes future maintenance cost of the custom wrapper is lower than switching to stdlib sqlite3, weighting past irreversible hours.",
        "logical_flaw_or_bias": "Sunk cost fallacy",
        "opposing_tradition": "Marginal utility decision theory and Unix simplicity.",
        "blunt_counter_argument": "The four days are gone regardless; keeping brittle complexity forces every future query and test to pay interest on that debt.",
        "falsification_test": "Time-box 45 minutes tomorrow at full rest to implement one core table in stdlib sqlite3 and compare line count and test clarity.",
        "uncomfortable_question": "If you inherited this codebase today with zero hours invested, would you keep the custom ORM wrapper?",
        "contradiction_detected": 0,
        "contradiction_note": "",
        "model_id": "deterministic-seed-v1",
        "is_offline_fallback": 1,
    },
    {
        "claim_text": "Only selecting benchmark prompts where our prompt template already succeeded gives a cleaner signal of peak capability.",
        "context_domain": "ml_research",
        "energy_level": "high",
        "mode": "full_dialectic",
        "steelman": "Isolating known-solvable subsets can help debug upper-bound latency or formatting deterministic regressions.",
        "hidden_assumption": "Assumes filtering out failure modes measures capability rather than manufacturing an upward-biased metric.",
        "logical_flaw_or_bias": "Confirmation bias",
        "opposing_tradition": "Popperian falsificationism and pre-registered benchmark evaluation.",
        "blunt_counter_argument": "Curating prompts post-hoc is textbook cherry-picking that invalidates any comparison across ablation conditions.",
        "falsification_test": "Freeze a balanced 30-item benchmark before tuning prompts and report mean and standard deviation across all items.",
        "uncomfortable_question": "Would you trust an external paper whose authors discarded every test case their method failed?",
        "contradiction_detected": 0,
        "contradiction_note": "",
        "model_id": "deterministic-seed-v1",
        "is_offline_fallback": 1,
    },
)


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory, WAL journaling, and foreign keys enabled."""
    target = str(db_path) if str(db_path) == ":memory:" else str(Path(db_path))
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    if target != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _build_seed_daily_logs(anchor_date: date | None = None) -> list[dict[str, Any]]:
    """Generate 7 contiguous days of synthetic daily telemetry logs."""
    end_date = anchor_date or date.today()
    # (days_ago, energy_level, focus_minutes, discomfort_rep_done, sleep_hours, habits_completed, notes)
    specs: tuple[tuple[int, str, int, int, float, int, str], ...] = (
        (6, "high", 195, 1, 7.8, 5, "Completed storage schema design and baseline SQLite benchmarks."),
        (5, "medium", 170, 1, 7.2, 5, "Implemented structured JSON schema validator and edge-case fixtures."),
        (4, "low", 115, 0, 5.6, 4, "Reduced rest; scaled target to 60% and focused on bounded unit tests."),
        (3, "medium", 180, 1, 7.5, 6, "Restored baseline rest; profiled local quantized model latency."),
        (2, "high", 210, 1, 8.0, 6, "Built multi-seed ablation runner and contradiction test pairs."),
        (1, "medium", 165, 1, 7.1, 5, "Refined responsive navigation layout and LAN endpoint timeout handling."),
        (0, "medium", 150, 1, 7.4, 4, "Audited recurring cognitive flaws and documented ablation reproducibility."),
    )

    seeded_logs: list[dict[str, Any]] = []
    for days_ago, energy, focus_min, discomfort, sleep_h, habits_done, notes in specs:
        log_day = (end_date - timedelta(days=days_ago)).isoformat()
        guardrail = evaluate_recovery_guardrail(
            energy_level=energy,
            sleep_hours=sleep_h,
            recent_logs=seeded_logs,
        )
        score = compute_consistency_score(
            focus_minutes=focus_min,
            energy_level=energy,
            habits_completed=habits_done,
            habits_total=6,
            discomfort_rep_done=bool(discomfort),
            focus_target_minutes=DEFAULT_FOCUS_TARGET_MINUTES,
            guardrail_triggered=guardrail.triggered,
        )
        seeded_logs.append(
            {
                "log_date": log_day,
                "energy_level": energy,
                "focus_minutes": focus_min,
                "focus_target_minutes": DEFAULT_FOCUS_TARGET_MINUTES,
                "discomfort_rep_done": discomfort,
                "sleep_hours": sleep_h,
                "habits_completed": habits_done,
                "habits_total": 6,
                "consistency_score": score,
                "notes": notes,
            }
        )
    return seeded_logs


def seed_synthetic_data(conn: sqlite3.Connection, anchor_date: date | None = None) -> None:
    """Populate synthetic habits, roadmap nodes, 7-day logs, and starter critiques if tables are empty."""
    today_str = (anchor_date or date.today()).isoformat()

    habits_count = conn.execute("SELECT COUNT(*) FROM trait_habits").fetchone()[0]
    if habits_count == 0:
        for habit in SYNTHETIC_HABITS:
            conn.execute(
                """
                INSERT INTO trait_habits (
                    title, trait_category, protocol, anti_sycophancy_cue,
                    completed_today, streak_days, last_completed_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    habit["title"],
                    habit["trait_category"],
                    habit["protocol"],
                    habit["anti_sycophancy_cue"],
                    habit["completed_today"],
                    habit["streak_days"],
                    today_str if habit["completed_today"] else None,
                ),
            )

    nodes_count = conn.execute("SELECT COUNT(*) FROM roadmap_nodes").fetchone()[0]
    if nodes_count == 0:
        for node in SYNTHETIC_ROADMAP_NODES:
            conn.execute(
                """
                INSERT INTO roadmap_nodes (
                    order_index, track, title, status,
                    pros, cons, essential_skills, mastery_artifact
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node["order_index"],
                    node["track"],
                    node["title"],
                    node["status"],
                    node["pros"],
                    node["cons"],
                    node["essential_skills"],
                    node["mastery_artifact"],
                ),
            )

    logs_count = conn.execute("SELECT COUNT(*) FROM daily_logs").fetchone()[0]
    if logs_count == 0:
        for log_row in _build_seed_daily_logs(anchor_date=anchor_date):
            conn.execute(
                """
                INSERT INTO daily_logs (
                    log_date, energy_level, focus_minutes, focus_target_minutes,
                    discomfort_rep_done, sleep_hours, habits_completed, habits_total,
                    consistency_score, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_row["log_date"],
                    log_row["energy_level"],
                    log_row["focus_minutes"],
                    log_row["focus_target_minutes"],
                    log_row["discomfort_rep_done"],
                    log_row["sleep_hours"],
                    log_row["habits_completed"],
                    log_row["habits_total"],
                    log_row["consistency_score"],
                    log_row["notes"],
                ),
            )

    critiques_count = conn.execute("SELECT COUNT(*) FROM critiques").fetchone()[0]
    if critiques_count == 0:
        base_dt = datetime.now(timezone.utc) - timedelta(days=4)
        for idx, item in enumerate(SYNTHETIC_CRITIQUES):
            created_ts = (base_dt + timedelta(days=idx)).isoformat()
            conn.execute(
                """
                INSERT INTO critiques (
                    created_at, claim_text, context_domain, energy_level, mode,
                    steelman, hidden_assumption, logical_flaw_or_bias, opposing_tradition,
                    blunt_counter_argument, falsification_test, uncomfortable_question,
                    contradiction_detected, contradiction_note, model_id, is_offline_fallback
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_ts,
                    item["claim_text"],
                    item["context_domain"],
                    item["energy_level"],
                    item["mode"],
                    item["steelman"],
                    item["hidden_assumption"],
                    item["logical_flaw_or_bias"],
                    item["opposing_tradition"],
                    item["blunt_counter_argument"],
                    item["falsification_test"],
                    item["falsification_test"] if "uncomfortable_question" not in item else item["uncomfortable_question"],
                    item["contradiction_detected"],
                    item["contradiction_note"],
                    item["model_id"],
                    item["is_offline_fallback"],
                ),
            )

    conn.commit()


def init_db(
    db_path: str | Path = DEFAULT_DB_PATH,
    seed: bool = True,
    anchor_date: date | None = None,
) -> Path:
    """Create all SQLite v1 + v2 tables and optionally seed synthetic starter fixtures."""
    resolved = Path(db_path)
    if str(db_path) != ":memory:":
        resolved.parent.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.executescript(SCHEMA_V2_SQL)
        conn.execute(
            """
            INSERT OR IGNORE INTO workspaces (id, name, memory_opt_in, default_mode, created_at)
            VALUES ('default', 'Personal Workspace', 0, 'adversary', ?)
            """,
            (now_iso,),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO entitlements (
                id, tier, status, source, daily_hosted_limit,
                attachments_vision_enabled, priority_routing_enabled
            ) VALUES (1, 'free', 'active', 'local_default', 15, 0, 0)
            """
        )
        conn.commit()
        if seed:
            seed_synthetic_data(conn, anchor_date=anchor_date)
    return resolved


def get_setting(key: str, default: str = "", db_path: str | Path = DEFAULT_DB_PATH) -> str:
    """Fetch an application setting from SQLite, returning `default` when absent."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default


def set_setting(key: str, value: str, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Insert or update an application setting in SQLite."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )
        conn.commit()


def insert_critique(
    claim_text: str,
    critique_fields: Mapping[str, Any],
    model_id: str,
    context_domain: str = "general",
    energy_level: str = "medium",
    mode: str = "full_dialectic",
    contradiction_detected: bool = False,
    contradiction_note: str = "",
    is_offline_fallback: bool = False,
    created_at: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Persist a validated structured critique and return its row ID."""
    level = validate_energy_level(energy_level)
    ts = created_at or datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO critiques (
                created_at, claim_text, context_domain, energy_level, mode,
                steelman, hidden_assumption, logical_flaw_or_bias, opposing_tradition,
                blunt_counter_argument, falsification_test, uncomfortable_question,
                contradiction_detected, contradiction_note, model_id, is_offline_fallback
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                claim_text.strip(),
                context_domain.strip() or "general",
                level,
                mode,
                str(critique_fields["steelman"]),
                str(critique_fields["hidden_assumption"]),
                str(critique_fields["logical_flaw_or_bias"]),
                str(critique_fields["opposing_tradition"]),
                str(critique_fields["blunt_counter_argument"]),
                str(critique_fields["falsification_test"]),
                str(critique_fields["uncomfortable_question"]),
                1 if contradiction_detected else 0,
                contradiction_note,
                model_id,
                1 if is_offline_fallback else 0,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_critiques(limit: int = 50, db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """Return recent critiques ordered newest first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM critiques ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(row) for row in rows]


def list_daily_logs(limit: int = 30, db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """Return daily logs ordered chronologically ascending (up to the latest `limit` days)."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM daily_logs ORDER BY log_date DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        chronological = [dict(row) for row in reversed(rows)]
        return chronological


def get_latest_daily_log(db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    """Return the most recent daily log entry, or None if the table is empty."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM daily_logs ORDER BY log_date DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row is not None else None


def upsert_daily_log(
    log_date: str,
    energy_level: str,
    focus_minutes: int,
    discomfort_rep_done: bool | int,
    sleep_hours: float = 7.5,
    habits_completed: int | None = None,
    habits_total: int | None = None,
    focus_target_minutes: int = DEFAULT_FOCUS_TARGET_MINUTES,
    notes: str = "",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Insert or update a daily telemetry record and recompute its energy-aware consistency score."""
    level = validate_energy_level(energy_level)
    with get_connection(db_path) as conn:
        if habits_completed is None or habits_total is None:
            row_counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(completed_today), 0) AS done FROM trait_habits"
            ).fetchone()
            resolved_total = int(row_counts["total"]) if int(row_counts["total"]) > 0 else 6
            resolved_done = int(row_counts["done"])
            if habits_completed is None:
                habits_completed = resolved_done
            if habits_total is None:
                habits_total = resolved_total

        prior_rows = conn.execute(
            "SELECT * FROM daily_logs WHERE log_date < ? ORDER BY log_date ASC LIMIT 7",
            (log_date,),
        ).fetchall()
        prior_dicts = [dict(r) for r in prior_rows]

        guardrail = evaluate_recovery_guardrail(
            energy_level=level,
            sleep_hours=float(sleep_hours),
            recent_logs=prior_dicts,
        )
        score = compute_consistency_score(
            focus_minutes=int(focus_minutes),
            energy_level=level,
            habits_completed=int(habits_completed),
            habits_total=int(habits_total),
            discomfort_rep_done=bool(discomfort_rep_done),
            focus_target_minutes=int(focus_target_minutes),
            guardrail_triggered=guardrail.triggered,
        )

        conn.execute(
            """
            INSERT INTO daily_logs (
                log_date, energy_level, focus_minutes, focus_target_minutes,
                discomfort_rep_done, sleep_hours, habits_completed, habits_total,
                consistency_score, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(log_date) DO UPDATE SET
                energy_level = excluded.energy_level,
                focus_minutes = excluded.focus_minutes,
                focus_target_minutes = excluded.focus_target_minutes,
                discomfort_rep_done = excluded.discomfort_rep_done,
                sleep_hours = excluded.sleep_hours,
                habits_completed = excluded.habits_completed,
                habits_total = excluded.habits_total,
                consistency_score = excluded.consistency_score,
                notes = excluded.notes
            """,
            (
                log_date,
                level,
                max(int(focus_minutes), 0),
                max(int(focus_target_minutes), 1),
                1 if bool(discomfort_rep_done) else 0,
                max(float(sleep_hours), 0.0),
                max(int(habits_completed), 0),
                max(int(habits_total), 1),
                score,
                notes.strip(),
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM daily_logs WHERE log_date = ?", (log_date,)
        ).fetchone()
        return dict(updated)


def list_trait_habits(db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """Return all high-composure habits ordered by ID."""
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM trait_habits ORDER BY id ASC").fetchall()
        return [dict(row) for row in rows]


def toggle_trait_habit(
    habit_id: int,
    completed: bool,
    today_date: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Toggle daily completion state of a habit and sync today's daily log score if present."""
    day_str = today_date or date.today().isoformat()
    with get_connection(db_path) as conn:
        current = conn.execute(
            "SELECT * FROM trait_habits WHERE id = ?", (int(habit_id),)
        ).fetchone()
        if current is None:
            raise KeyError(f"Habit id={habit_id} not found.")

        was_completed = bool(current["completed_today"])
        streak = int(current["streak_days"])
        if completed and not was_completed:
            streak += 1
            last_date = day_str
        elif not completed and was_completed:
            streak = max(streak - 1, 0)
            last_date = None
        else:
            last_date = current["last_completed_date"]

        conn.execute(
            """
            UPDATE trait_habits
            SET completed_today = ?, streak_days = ?, last_completed_date = ?
            WHERE id = ?
            """,
            (1 if completed else 0, streak, last_date, int(habit_id)),
        )

        # Sync today's daily_log consistency score if today's log exists.
        today_log = conn.execute(
            "SELECT * FROM daily_logs WHERE log_date = ?", (day_str,)
        ).fetchone()
        if today_log is not None:
            counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(completed_today), 0) AS done FROM trait_habits"
            ).fetchone()
            prior_rows = conn.execute(
                "SELECT * FROM daily_logs WHERE log_date < ? ORDER BY log_date ASC LIMIT 7",
                (day_str,),
            ).fetchall()
            guardrail = evaluate_recovery_guardrail(
                energy_level=str(today_log["energy_level"]),
                sleep_hours=float(today_log["sleep_hours"]),
                recent_logs=[dict(r) for r in prior_rows],
            )
            new_score = compute_consistency_score(
                focus_minutes=int(today_log["focus_minutes"]),
                energy_level=str(today_log["energy_level"]),
                habits_completed=int(counts["done"]),
                habits_total=max(int(counts["total"]), 1),
                discomfort_rep_done=bool(today_log["discomfort_rep_done"]),
                focus_target_minutes=int(today_log["focus_target_minutes"]),
                guardrail_triggered=guardrail.triggered,
            )
            conn.execute(
                """
                UPDATE daily_logs
                SET habits_completed = ?, habits_total = ?, consistency_score = ?
                WHERE log_date = ?
                """,
                (int(counts["done"]), max(int(counts["total"]), 1), new_score, day_str),
            )

        conn.commit()
        updated = conn.execute(
            "SELECT * FROM trait_habits WHERE id = ?", (int(habit_id),)
        ).fetchone()
        return dict(updated)


def add_trait_habit(
    title: str,
    trait_category: str,
    protocol: str,
    anti_sycophancy_cue: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Create a custom composure habit protocol and return its ID."""
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO trait_habits (
                title, trait_category, protocol, anti_sycophancy_cue,
                completed_today, streak_days, last_completed_date
            ) VALUES (?, ?, ?, ?, 0, 0, NULL)
            """,
            (
                title.strip(),
                trait_category.strip() or "Cognitive Rigor",
                protocol.strip(),
                anti_sycophancy_cue.strip(),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_roadmap_nodes(
    track: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return roadmap nodes ordered by `order_index`, optionally filtered by track."""
    with get_connection(db_path) as conn:
        if track and track in ("Systems", "AI/ML"):
            rows = conn.execute(
                "SELECT * FROM roadmap_nodes WHERE track = ? ORDER BY order_index ASC",
                (track,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM roadmap_nodes ORDER BY order_index ASC"
            ).fetchall()
        return [dict(row) for row in rows]


def update_roadmap_node_status(
    node_id: int,
    status: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Update a roadmap node's progression status ('locked', 'in_progress', 'mastered')."""
    if status not in ("locked", "in_progress", "mastered"):
        raise ValueError(f"Invalid roadmap status: {status!r}")
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            "UPDATE roadmap_nodes SET status = ? WHERE id = ?",
            (status, int(node_id)),
        )
        if cursor.rowcount == 0:
            raise KeyError(f"Roadmap node id={node_id} not found.")
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM roadmap_nodes WHERE id = ?", (int(node_id),)
        ).fetchone()
        return dict(updated)


def insert_experiment_run(
    condition: str,
    prompt_hash: str,
    schema_hash: str,
    model_id: str,
    seed: int,
    schema_validity_rate: float,
    sycophancy_pushback_rate: float,
    contradiction_f1: float,
    mean_latency_ms: float,
    metrics: Mapping[str, Any] | None = None,
    is_dry_run: bool = False,
    run_id: str | None = None,
    timestamp: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    """Record a reproducible ablation experiment run in `experiment_runs`."""
    resolved_run_id = run_id or f"{condition}-s{seed}-{uuid.uuid4().hex[:8]}"
    resolved_ts = timestamp or datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(dict(metrics or {}), sort_keys=True)

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO experiment_runs (
                run_id, condition, prompt_hash, schema_hash, model_id, seed,
                is_dry_run, schema_validity_rate, sycophancy_pushback_rate,
                contradiction_f1, mean_latency_ms, metrics_json, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_run_id,
                condition,
                prompt_hash,
                schema_hash,
                model_id,
                int(seed),
                1 if is_dry_run else 0,
                float(schema_validity_rate),
                float(sycophancy_pushback_rate),
                float(contradiction_f1),
                float(mean_latency_ms),
                payload_json,
                resolved_ts,
            ),
        )
        conn.commit()
    return resolved_run_id


def list_experiment_runs(
    limit: int = 100,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return recorded experiment runs ordered newest first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM experiment_runs ORDER BY timestamp DESC, run_id ASC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Dialectic OS v2 — Conversational Threads, Branching, FTS5, Usage & Billing
# ---------------------------------------------------------------------------


def validate_chat_mode(mode: str) -> str:
    """Normalize and validate conversational persona mode."""
    normalized = (mode or "adversary").strip().lower()
    alias_map = {
        "adversary / no-sycophancy": "adversary",
        "no-sycophancy": "adversary",
        "full_dialectic": "adversary",
    }
    normalized = alias_map.get(normalized, normalized)
    if normalized not in CHAT_MODES:
        raise ValueError(f"Invalid chat mode {mode!r}; expected one of {CHAT_MODES}.")
    return normalized


def auto_generate_chat_title(first_prompt: str, max_words: int = 6) -> str:
    """Derive a concise, calm 4-6 word thread title from the user's opening message."""
    cleaned = re.sub(r"```[\s\S]*?```", " ", first_prompt or "")
    cleaned = re.sub(r"[#>*_`~\[\]()]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "New Dialectic"
    first_sentence = re.split(r"[.!?\n]", cleaned)[0].strip() or cleaned
    words = first_sentence.split()
    snippet = " ".join(words[:max_words]).rstrip(",;:-")
    if len(words) > max_words:
        snippet += "…"
    return snippet[:64] or "New Dialectic"


def get_workspace(
    workspace_id: str = "default",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any] | None:
    """Fetch a workspace record by ID."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        return dict(row) if row is not None else None


def list_workspaces(db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """Return all workspaces ordered by creation timestamp."""
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM workspaces ORDER BY created_at ASC").fetchall()
        return [dict(r) for r in rows]


def set_workspace_memory_opt_in(
    opt_in: bool,
    workspace_id: str = "default",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Enable or disable opt-in episodic/semantic memory for a workspace."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO workspaces (id, name, memory_opt_in, default_mode, created_at)
            VALUES (?, 'Personal Workspace', ?, 'adversary', ?)
            ON CONFLICT(id) DO UPDATE SET memory_opt_in = excluded.memory_opt_in
            """,
            (workspace_id, 1 if opt_in else 0, now_iso),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        return dict(updated)


def _decode_chat_row(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    data = dict(row)
    try:
        data["tags"] = json.loads(data.get("tags_json") or "[]")
    except json.JSONDecodeError:
        data["tags"] = []
    return data


def create_chat(
    title: str = "New Dialectic",
    *,
    mode: str = "adversary",
    workspace_id: str = "default",
    folder: str = "",
    tags: Sequence[str] = (),
    is_pinned: bool = False,
    title_source: str = "auto",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Create a new conversation thread and return its row dictionary."""
    valid_mode = validate_chat_mode(mode)
    chat_id = f"chat_{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_tags = [str(t).strip() for t in tags if str(t).strip()]
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO workspaces (id, name, memory_opt_in, default_mode, created_at)
            VALUES (?, 'Personal Workspace', 0, 'adversary', ?)
            """,
            (workspace_id, now_iso),
        )
        conn.execute(
            """
            INSERT INTO chats (
                id, workspace_id, title, title_source, mode, folder, tags_json,
                is_pinned, is_archived, active_leaf_message_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)
            """,
            (
                chat_id,
                workspace_id,
                (title or "New Dialectic").strip(),
                title_source,
                valid_mode,
                folder.strip(),
                json.dumps(clean_tags),
                1 if is_pinned else 0,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return _decode_chat_row(row)


def get_chat(chat_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    """Return a single chat thread by ID, or None if missing."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return _decode_chat_row(row) if row is not None else None


def list_chats(
    *,
    workspace_id: str = "default",
    folder: str | None = None,
    tag: str | None = None,
    pinned_only: bool = False,
    include_archived: bool = False,
    limit: int = 100,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """List threads ordered by pinned status first, then most recently active."""
    clauses = ["workspace_id = ?"]
    params: list[Any] = [workspace_id]
    if not include_archived:
        clauses.append("is_archived = 0")
    if pinned_only:
        clauses.append("is_pinned = 1")
    if folder is not None and folder.strip():
        clauses.append("LOWER(folder) = LOWER(?)")
        params.append(folder.strip())

    sql = f"""
        SELECT * FROM chats
        WHERE {' AND '.join(clauses)}
        ORDER BY is_pinned DESC, updated_at DESC
        LIMIT ?
    """
    params.append(int(limit))
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        decoded = [_decode_chat_row(r) for r in rows]
    if tag and tag.strip():
        needle = tag.strip().lower()
        decoded = [c for c in decoded if any(str(t).lower() == needle for t in c.get("tags", []))]
    return decoded


def update_chat(
    chat_id: str,
    *,
    title: str | None = None,
    title_source: str | None = None,
    mode: str | None = None,
    folder: str | None = None,
    tags: Sequence[str] | None = None,
    is_pinned: bool | None = None,
    is_archived: bool | None = None,
    active_leaf_message_id: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Update mutable thread metadata and sync FTS title entries when renamed."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if row is None:
            raise KeyError(f"Chat {chat_id!r} not found.")
        cur = dict(row)

        new_title = title.strip() if (title is not None and title.strip()) else str(cur["title"])
        new_source = title_source if title_source is not None else (
            "user" if title is not None else str(cur["title_source"])
        )
        new_mode = validate_chat_mode(mode) if mode is not None else str(cur["mode"])
        new_folder = folder.strip() if folder is not None else str(cur["folder"])
        new_tags_json = (
            json.dumps([str(t).strip() for t in tags if str(t).strip()])
            if tags is not None
            else str(cur["tags_json"])
        )
        new_pin = (1 if is_pinned else 0) if is_pinned is not None else int(cur["is_pinned"])
        new_arch = (1 if is_archived else 0) if is_archived is not None else int(cur["is_archived"])
        new_leaf = (
            active_leaf_message_id
            if active_leaf_message_id is not None
            else cur["active_leaf_message_id"]
        )

        conn.execute(
            """
            UPDATE chats
            SET title = ?, title_source = ?, mode = ?, folder = ?, tags_json = ?,
                is_pinned = ?, is_archived = ?, active_leaf_message_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_title,
                new_source,
                new_mode,
                new_folder,
                new_tags_json,
                new_pin,
                new_arch,
                new_leaf,
                now_iso,
                chat_id,
            ),
        )
        if title is not None and new_title != cur["title"]:
            conn.execute(
                "UPDATE messages_fts SET title = ? WHERE chat_id = ?",
                (new_title, chat_id),
            )
        conn.commit()
        updated = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return _decode_chat_row(updated)


def delete_chat(chat_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Delete a chat thread, its cascaded messages/audits/attachments, and FTS5 index rows."""
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM messages_fts WHERE chat_id = ?", (chat_id,))
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        conn.commit()


def insert_message(
    chat_id: str,
    role: str,
    content_md: str = "",
    *,
    parent_id: str | None = None,
    status: str = "complete",
    error_code: str | None = None,
    route: str | None = None,
    provider: str | None = None,
    model_id: str | None = None,
    mode: str = "adversary",
    prompt_hash: str | None = None,
    schema_hash: str | None = None,
    ttft_ms: float | None = None,
    latency_ms: float | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    set_active_leaf: bool = True,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Insert a message into the thread's branching tree, auto-title on turn 1, and update FTS5."""
    if role not in ("user", "assistant", "system"):
        raise ValueError(f"Invalid role: {role!r}")
    if status not in ("streaming", "complete", "stopped", "error"):
        raise ValueError(f"Invalid message status: {status!r}")
    valid_mode = validate_chat_mode(mode)
    msg_id = f"msg_{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as conn:
        chat_row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat_row is None:
            raise KeyError(f"Chat {chat_id!r} not found.")

        if parent_id is None:
            sibling_count = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE chat_id = ? AND parent_id IS NULL",
                (chat_id,),
            ).fetchone()[0]
        else:
            sibling_count = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE chat_id = ? AND parent_id = ?",
                (chat_id, parent_id),
            ).fetchone()[0]

        conn.execute(
            """
            INSERT INTO messages (
                id, chat_id, parent_id, branch_index, role, content_md, status,
                error_code, route, provider, model_id, mode, prompt_hash, schema_hash,
                ttft_ms, latency_ms, prompt_tokens, completion_tokens, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                chat_id,
                parent_id,
                int(sibling_count),
                role,
                content_md,
                status,
                error_code,
                route,
                provider,
                model_id,
                valid_mode,
                prompt_hash,
                schema_hash,
                ttft_ms,
                latency_ms,
                max(0, int(prompt_tokens)),
                max(0, int(completion_tokens)),
                now_iso,
            ),
        )

        chat_title = str(chat_row["title"])
        if (
            role == "user"
            and content_md.strip()
            and str(chat_row["title_source"]) == "auto"
            and chat_title == "New Dialectic"
        ):
            chat_title = auto_generate_chat_title(content_md)
            conn.execute(
                "UPDATE chats SET title = ? WHERE id = ?",
                (chat_title, chat_id),
            )

        if set_active_leaf:
            conn.execute(
                "UPDATE chats SET active_leaf_message_id = ?, updated_at = ? WHERE id = ?",
                (msg_id, now_iso, chat_id),
            )
        else:
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_iso, chat_id))

        conn.execute(
            "INSERT INTO messages_fts (chat_id, message_id, title, content_md) VALUES (?, ?, ?, ?)",
            (chat_id, msg_id, chat_title, content_md),
        )
        conn.commit()
        created = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(created)


def update_message(
    message_id: str,
    *,
    content_md: str | None = None,
    status: str | None = None,
    error_code: str | None = None,
    route: str | None = None,
    provider: str | None = None,
    model_id: str | None = None,
    prompt_hash: str | None = None,
    schema_hash: str | None = None,
    ttft_ms: float | None = None,
    latency_ms: float | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Finalize or update a streamed message and refresh its FTS5 search index entry."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None:
            raise KeyError(f"Message {message_id!r} not found.")
        cur = dict(row)

        new_content = content_md if content_md is not None else str(cur["content_md"])
        new_status = status if status is not None else str(cur["status"])
        new_err = error_code if error_code is not None else cur["error_code"]
        new_route = route if route is not None else cur["route"]
        new_provider = provider if provider is not None else cur["provider"]
        new_model = model_id if model_id is not None else cur["model_id"]
        new_p_hash = prompt_hash if prompt_hash is not None else cur["prompt_hash"]
        new_s_hash = schema_hash if schema_hash is not None else cur["schema_hash"]
        new_ttft = ttft_ms if ttft_ms is not None else cur["ttft_ms"]
        new_lat = latency_ms if latency_ms is not None else cur["latency_ms"]
        new_ptok = int(prompt_tokens) if prompt_tokens is not None else int(cur["prompt_tokens"])
        new_ctok = int(completion_tokens) if completion_tokens is not None else int(cur["completion_tokens"])

        conn.execute(
            """
            UPDATE messages
            SET content_md = ?, status = ?, error_code = ?, route = ?, provider = ?,
                model_id = ?, prompt_hash = ?, schema_hash = ?, ttft_ms = ?, latency_ms = ?,
                prompt_tokens = ?, completion_tokens = ?
            WHERE id = ?
            """,
            (
                new_content,
                new_status,
                new_err,
                new_route,
                new_provider,
                new_model,
                new_p_hash,
                new_s_hash,
                new_ttft,
                new_lat,
                max(0, new_ptok),
                max(0, new_ctok),
                message_id,
            ),
        )
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_iso, cur["chat_id"]))
        if content_md is not None:
            chat_row = conn.execute("SELECT title FROM chats WHERE id = ?", (cur["chat_id"],)).fetchone()
            chat_title = str(chat_row["title"]) if chat_row is not None else ""
            conn.execute("DELETE FROM messages_fts WHERE message_id = ?", (message_id,))
            conn.execute(
                "INSERT INTO messages_fts (chat_id, message_id, title, content_md) VALUES (?, ?, ?, ?)",
                (cur["chat_id"], message_id, chat_title, new_content),
            )
        conn.commit()
        updated = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(updated)


def upsert_message_audit(
    message_id: str,
    audit_fields: Mapping[str, Any],
    *,
    contradiction_detected: bool = False,
    contradiction_memory_id: str | None = None,
    contradiction_note: str = "",
    energy_guardrail_active: bool = False,
    is_offline_fallback: bool = False,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Attach a structured 7-field anti-sycophancy audit record to an assistant message."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO message_audits (
                message_id, steelman, hidden_assumption, logical_flaw_or_bias,
                opposing_tradition, blunt_counter_argument, falsification_test,
                uncomfortable_question, contradiction_detected, contradiction_memory_id,
                contradiction_note, energy_guardrail_active, is_offline_fallback
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                steelman = excluded.steelman,
                hidden_assumption = excluded.hidden_assumption,
                logical_flaw_or_bias = excluded.logical_flaw_or_bias,
                opposing_tradition = excluded.opposing_tradition,
                blunt_counter_argument = excluded.blunt_counter_argument,
                falsification_test = excluded.falsification_test,
                uncomfortable_question = excluded.uncomfortable_question,
                contradiction_detected = excluded.contradiction_detected,
                contradiction_memory_id = excluded.contradiction_memory_id,
                contradiction_note = excluded.contradiction_note,
                energy_guardrail_active = excluded.energy_guardrail_active,
                is_offline_fallback = excluded.is_offline_fallback
            """,
            (
                message_id,
                str(audit_fields["steelman"]),
                str(audit_fields["hidden_assumption"]),
                str(audit_fields["logical_flaw_or_bias"]),
                str(audit_fields["opposing_tradition"]),
                str(audit_fields["blunt_counter_argument"]),
                str(audit_fields["falsification_test"]),
                str(audit_fields["uncomfortable_question"]),
                1 if contradiction_detected else 0,
                contradiction_memory_id,
                contradiction_note,
                1 if energy_guardrail_active else 0,
                1 if is_offline_fallback else 0,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM message_audits WHERE message_id = ?", (message_id,)).fetchone()
        return dict(row)


def get_message_audit(
    message_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any] | None:
    """Fetch the collapsible Dialectic Audit drawer record for `message_id`."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM message_audits WHERE message_id = ?", (message_id,)).fetchone()
        return dict(row) if row is not None else None


def insert_message_attachment(
    message_id: str,
    *,
    kind: str,
    file_name: str,
    mime_type: str,
    byte_size: int,
    sha256: str,
    local_rel_path: str,
    extracted_text: str = "",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Attach an image, PDF, or text file record to a message."""
    if kind not in ("image", "pdf", "text"):
        raise ValueError(f"Invalid attachment kind: {kind!r}")
    att_id = f"att_{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO message_attachments (
                id, message_id, kind, file_name, mime_type, byte_size,
                sha256, local_rel_path, extracted_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                att_id,
                message_id,
                kind,
                file_name,
                mime_type,
                int(byte_size),
                sha256,
                local_rel_path,
                extracted_text,
                now_iso,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM message_attachments WHERE id = ?", (att_id,)).fetchone()
        return dict(row)


def list_message_attachments(
    message_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return all attachments associated with `message_id`."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM message_attachments WHERE message_id = ? ORDER BY created_at ASC",
            (message_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_active_branch_messages(
    chat_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Reconstruct the active root-to-leaf message sequence with sibling branch navigation metadata."""
    with get_connection(db_path) as conn:
        chat_row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat_row is None:
            return []
        all_rows = conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY branch_index ASC, created_at ASC",
            (chat_id,),
        ).fetchall()
        if not all_rows:
            return []

        by_id: dict[str, dict[str, Any]] = {str(r["id"]): dict(r) for r in all_rows}
        children_by_parent: dict[str | None, list[str]] = {}
        for r in all_rows:
            pid = r["parent_id"]
            children_by_parent.setdefault(pid, []).append(str(r["id"]))

        leaf_id = chat_row["active_leaf_message_id"]
        if not leaf_id or leaf_id not in by_id:
            leaf_id = str(all_rows[-1]["id"])

        # Walk upward from active leaf to root, guarding against accidental cycles.
        chain_ids: list[str] = []
        visited: set[str] = set()
        cursor_id: str | None = str(leaf_id)
        while cursor_id and cursor_id in by_id and cursor_id not in visited:
            visited.add(cursor_id)
            chain_ids.append(cursor_id)
            cursor_id = by_id[cursor_id]["parent_id"]
        chain_ids.reverse()

        audit_rows = conn.execute(
            f"SELECT * FROM message_audits WHERE message_id IN ({','.join('?' for _ in chain_ids)})",
            tuple(chain_ids),
        ).fetchall()
        audits_by_msg = {str(a["message_id"]): dict(a) for a in audit_rows}

        att_rows = conn.execute(
            f"SELECT * FROM message_attachments WHERE message_id IN ({','.join('?' for _ in chain_ids)}) ORDER BY created_at ASC",
            tuple(chain_ids),
        ).fetchall()
        atts_by_msg: dict[str, list[dict[str, Any]]] = {}
        for att in att_rows:
            atts_by_msg.setdefault(str(att["message_id"]), []).append(dict(att))

        enriched_chain: list[dict[str, Any]] = []
        for mid in chain_ids:
            msg = dict(by_id[mid])
            siblings = children_by_parent.get(msg["parent_id"], [mid])
            msg["sibling_ids"] = siblings
            msg["sibling_index"] = siblings.index(mid) if mid in siblings else 0
            msg["sibling_count"] = len(siblings)
            msg["audit"] = audits_by_msg.get(mid)
            msg["attachments"] = atts_by_msg.get(mid, [])
            enriched_chain.append(msg)
        return enriched_chain


def switch_message_branch(
    chat_id: str,
    target_message_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    """Switch active conversation branch to `target_message_id` and descend to its latest leaf."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, parent_id FROM messages WHERE chat_id = ? ORDER BY branch_index ASC, created_at ASC",
            (chat_id,),
        ).fetchall()
        by_id = {str(r["id"]): r for r in rows}
        if target_message_id not in by_id:
            raise KeyError(f"Message {target_message_id!r} not in chat {chat_id!r}.")

        children_map: dict[str, list[str]] = {}
        for r in rows:
            if r["parent_id"] is not None:
                children_map.setdefault(str(r["parent_id"]), []).append(str(r["id"]))

        leaf = target_message_id
        visited: set[str] = set()
        while leaf in children_map and leaf not in visited:
            visited.add(leaf)
            leaf = children_map[leaf][-1]

        conn.execute(
            "UPDATE chats SET active_leaf_message_id = ?, updated_at = ? WHERE id = ?",
            (leaf, datetime.now(timezone.utc).isoformat(), chat_id),
        )
        conn.commit()
        return leaf


def flag_message(
    message_id: str,
    reason: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Flag an AI-generated response for review/hiding (Google Play Generative AI policy requirement)."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "UPDATE messages SET is_flagged = 1, flag_reason = ? WHERE id = ?",
            (reason.strip() or "user_reported", message_id),
        )
        if cur.rowcount == 0:
            raise KeyError(f"Message {message_id!r} not found.")
        conn.commit()
        updated = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(updated)


def search_chats(
    query: str,
    *,
    workspace_id: str = "default",
    limit: int = 25,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Instant local FTS5 search across chat titles and message bodies with safe token escaping."""
    tokens = re.findall(r"[A-Za-z0-9]{2,}", (query or "").strip())
    if not tokens:
        return list_chats(workspace_id=workspace_id, limit=limit, db_path=db_path)

    fts_expr = " AND ".join(f'"{tok}"*' for tok in tokens[:8])
    with get_connection(db_path) as conn:
        fts_hits = conn.execute(
            """
            SELECT chat_id, snippet(messages_fts, 3, '[', ']', '…', 14) AS match_snippet
            FROM messages_fts
            WHERE messages_fts MATCH ?
            ORDER BY rank ASC
            LIMIT 120
            """,
            (fts_expr,),
        ).fetchall()

        snippet_by_chat: dict[str, str] = {}
        ordered_chat_ids: list[str] = []
        for hit in fts_hits:
            cid = str(hit["chat_id"])
            if cid not in snippet_by_chat:
                snippet_by_chat[cid] = str(hit["match_snippet"] or "")
                ordered_chat_ids.append(cid)

        if not ordered_chat_ids:
            return []

        placeholders = ",".join("?" for _ in ordered_chat_ids)
        rows = conn.execute(
            f"""
            SELECT * FROM chats
            WHERE id IN ({placeholders}) AND workspace_id = ? AND is_archived = 0
            """,
            (*ordered_chat_ids, workspace_id),
        ).fetchall()
        by_id = {str(r["id"]): _decode_chat_row(r) for r in rows}

        results: list[dict[str, Any]] = []
        for cid in ordered_chat_ids:
            if cid in by_id:
                chat_dict = by_id[cid]
                chat_dict["match_snippet"] = snippet_by_chat[cid]
                results.append(chat_dict)
                if len(results) >= int(limit):
                    break
        results.sort(key=lambda c: int(c.get("is_pinned", 0)), reverse=True)
        return results


def record_usage_ledger(
    *,
    route: str,
    provider: str,
    model_id: str,
    chat_id: str | None = None,
    message_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    ttft_ms: float | None = None,
    latency_ms: float | None = None,
    http_status: int | None = 200,
    retry_count: int = 0,
    error_code: str | None = None,
    day_utc: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    """Append a token/latency telemetry entry to `usage_ledger` (zero prompt text logged)."""
    if route not in ("hosted_proxy", "byok", "ollama_lan", "offline_fallback"):
        raise ValueError(f"Invalid route: {route!r}")
    now = datetime.now(timezone.utc)
    resolved_day = day_utc or now.date().isoformat()
    entry_id = f"use_{uuid.uuid4().hex[:12]}"
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO usage_ledger (
                id, day_utc, chat_id, message_id, route, provider, model_id,
                prompt_tokens, completion_tokens, ttft_ms, latency_ms,
                http_status, retry_count, error_code, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry_id,
                resolved_day,
                chat_id,
                message_id,
                route,
                provider,
                model_id,
                max(0, int(prompt_tokens)),
                max(0, int(completion_tokens)),
                ttft_ms,
                latency_ms,
                http_status,
                max(0, int(retry_count)),
                error_code,
                now.isoformat(),
            ),
        )
        conn.commit()
    return entry_id


def count_daily_usage(
    route: str = "hosted_proxy",
    day_utc: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Count successful message turns on `route` for `day_utc` (used for Free/Pro daily quota gating)."""
    resolved_day = day_utc or datetime.now(timezone.utc).date().isoformat()
    with get_connection(db_path) as conn:
        count = conn.execute(
            """
            SELECT COUNT(*) FROM usage_ledger
            WHERE day_utc = ? AND route = ? AND (error_code IS NULL OR error_code = '')
            """,
            (resolved_day, route),
        ).fetchone()[0]
        return int(count)


def get_usage_rollup(days: int = 7, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Return aggregated request count, tokens, and mean latency over the last `days` UTC days."""
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=max(0, int(days) - 1))).isoformat()
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_requests,
                COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                COALESCE(AVG(ttft_ms), 0.0) AS avg_ttft_ms
            FROM usage_ledger
            WHERE day_utc >= ?
            """,
            (cutoff,),
        ).fetchone()
        return {
            "total_requests": int(row["total_requests"]),
            "total_tokens": int(row["total_tokens"]),
            "avg_latency_ms": round(float(row["avg_latency_ms"]), 1),
            "avg_ttft_ms": round(float(row["avg_ttft_ms"]), 1),
        }


def get_entitlement(db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Fetch the local cached subscription entitlement state (`free` or `pro`)."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM entitlements WHERE id = 1").fetchone()
        if row is None:
            return {
                "id": 1,
                "tier": "free",
                "status": "active",
                "source": "local_default",
                "product_id": None,
                "daily_hosted_limit": 15,
                "attachments_vision_enabled": 0,
                "priority_routing_enabled": 0,
                "expires_at": None,
                "last_verified_at": None,
                "signed_entitlement_jwt": None,
            }
        return dict(row)


def upsert_entitlement(
    *,
    tier: str,
    status: str = "active",
    source: str = "local_default",
    product_id: str | None = None,
    daily_hosted_limit: int | None = None,
    attachments_vision_enabled: bool | None = None,
    priority_routing_enabled: bool | None = None,
    expires_at: str | None = None,
    signed_entitlement_jwt: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Update cached entitlement tier and quota capabilities."""
    if tier not in ("free", "pro"):
        raise ValueError(f"Invalid entitlement tier: {tier!r}")
    is_pro = tier == "pro" and status in ("active", "grace_period")
    resolved_limit = daily_hosted_limit if daily_hosted_limit is not None else (500 if is_pro else 15)
    resolved_vision = attachments_vision_enabled if attachments_vision_enabled is not None else is_pro
    resolved_priority = priority_routing_enabled if priority_routing_enabled is not None else is_pro
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO entitlements (
                id, tier, status, source, product_id, daily_hosted_limit,
                attachments_vision_enabled, priority_routing_enabled,
                expires_at, last_verified_at, signed_entitlement_jwt
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                tier = excluded.tier,
                status = excluded.status,
                source = excluded.source,
                product_id = excluded.product_id,
                daily_hosted_limit = excluded.daily_hosted_limit,
                attachments_vision_enabled = excluded.attachments_vision_enabled,
                priority_routing_enabled = excluded.priority_routing_enabled,
                expires_at = excluded.expires_at,
                last_verified_at = excluded.last_verified_at,
                signed_entitlement_jwt = excluded.signed_entitlement_jwt
            """,
            (
                tier,
                status,
                source,
                product_id,
                int(resolved_limit),
                1 if resolved_vision else 0,
                1 if resolved_priority else 0,
                expires_at,
                now_iso,
                signed_entitlement_jwt,
            ),
        )
        conn.commit()
    return get_entitlement(db_path=db_path)


def record_crash_event(
    category: str,
    message: str,
    *,
    stack_redacted: str = "",
    severity: str = "error",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    """Record a privacy-safe diagnostic error event (ring-buffered to latest 100 entries)."""
    event_id = f"err_{uuid.uuid4().hex[:12]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO crash_events (id, created_at, severity, category, message, stack_redacted)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_id, now_iso, severity, category[:64], message[:500], stack_redacted[:2000]),
        )
        conn.execute(
            """
            DELETE FROM crash_events WHERE id NOT IN (
                SELECT id FROM crash_events ORDER BY created_at DESC LIMIT 100
            )
            """
        )
        conn.commit()
    return event_id


def wipe_all_user_data(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    reseed_research_defaults: bool = False,
) -> dict[str, int]:
    """Delete all user chats, messages, attachments, memories, critiques, usage logs, and settings.

    Implements the in-app Google Play Data Deletion & Privacy Reset flow.
    """
    deleted_counts: dict[str, int] = {}
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        for table in (
            "messages_fts",
            "message_audits",
            "message_attachments",
            "messages",
            "chats",
            "memories",
            "usage_ledger",
            "crash_events",
            "critiques",
            "daily_logs",
            "app_settings",
        ):
            cur = conn.execute(f"DELETE FROM {table}")
            deleted_counts[table] = int(cur.rowcount)

        conn.execute("DELETE FROM workspaces")
        conn.execute(
            """
            INSERT INTO workspaces (id, name, memory_opt_in, default_mode, created_at)
            VALUES ('default', 'Personal Workspace', 0, 'adversary', ?)
            """,
            (now_iso,),
        )
        conn.execute("DELETE FROM entitlements")
        conn.execute(
            """
            INSERT INTO entitlements (
                id, tier, status, source, daily_hosted_limit,
                attachments_vision_enabled, priority_routing_enabled
            ) VALUES (1, 'free', 'active', 'local_default', 15, 0, 0)
            """
        )
        conn.commit()
        if reseed_research_defaults:
            seed_synthetic_data(conn)
        conn.execute("VACUUM")
    return deleted_counts
