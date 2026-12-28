"""Opt-in workspace episodic & semantic memory with local TF-IDF retrieval and contradiction linking.

Privacy guarantees:
- Strict opt-in per workspace (`memory_opt_in == 1` required for automatic extraction and prompt injection).
- Zero plaintext secret storage: rejects strings matching common API key / bearer token patterns.
- User controls: inspect, manual add, edit, pin, delete single memory, or wipe entire workspace memory.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from typing import Any, Sequence
import uuid

from core.adversary import STOPWORDS, _extract_stance_sets, _normalize_token, detect_contradiction
from core.db import DEFAULT_DB_PATH, get_connection, get_workspace

SECRET_LIKE_PATTERN = re.compile(
    r"(sk-[a-zA-Z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]{16,}|ghp_[A-Za-z0-9]{20,})",
    re.IGNORECASE,
)

SEMANTIC_PREFERENCE_MARKERS: tuple[str, ...] = (
    "i prefer",
    "we prefer",
    "always",
    "never",
    "must",
    "non-negotiable",
    "our architecture",
    "my rule",
    "our policy",
    "constraint",
    "standard",
    "commit to",
    "committed to",
    "strictly",
)

EPISODIC_CLAIM_MARKERS: tuple[str, ...] = (
    "we decided",
    "i decided",
    "we are building",
    "i am building",
    "shipping",
    "migrating",
    "switching to",
    "dropping",
    "skipping",
    "targeting",
    "deadline",
    "benchmark",
    "hypothesis",
    "plan to",
)


def compute_term_vector(text: str) -> dict[str, float]:
    """Compute an L2-normalized stem frequency vector using Python stdlib only."""
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower())
    stems = [
        _normalize_token(tok)
        for tok in tokens
        if len(tok) >= 3 and tok not in STOPWORDS
    ]
    if not stems:
        return {}
    counts = Counter(stems)
    norm = math.sqrt(sum(float(v * v) for v in counts.values()))
    if norm <= 0.0:
        return {}
    return {term: round(count / norm, 4) for term, count in counts.most_common(32)}


def cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    """Return cosine similarity in [0.0, 1.0] between two L2-normalized sparse vectors."""
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = sum(weight * vec_b.get(term, 0.0) for term, weight in vec_a.items())
    return max(0.0, min(1.0, round(dot, 4)))


def _infer_polarity_and_topics(text: str) -> tuple[str, list[str]]:
    """Derive coarse stance polarity and top topic stems for fast filtering."""
    endorsed_raw, rejected_raw, endorsed_stems, rejected_stems = _extract_stance_sets(text)
    if rejected_raw and not endorsed_raw:
        polarity = "negative"
    elif rejected_raw and endorsed_raw:
        polarity = "mixed"
    elif endorsed_raw:
        polarity = "affirmative"
    else:
        polarity = "neutral"
    topics = sorted((endorsed_stems | rejected_stems))[:8]
    return polarity, topics


def classify_candidate_memory(user_text: str) -> tuple[bool, str, str]:
    """Check if a user message contains a durable semantic rule or episodic claim worth remembering.

    Returns `(should_store, kind, cleaned_claim)`.
    """
    cleaned = re.sub(r"\s+", " ", (user_text or "").strip())
    if len(cleaned) < 20:
        return False, "episodic", ""
    if SECRET_LIKE_PATTERN.search(cleaned):
        return False, "episodic", ""

    # Pick the highest-signal declarative sentence (skip pure short questions).
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?\n])\s+", cleaned)
        if len(s.strip()) >= 20 and not s.strip().endswith("?")
    ]
    if not sentences:
        return False, "episodic", ""

    best_sentence = sentences[0]
    lowered_all = cleaned.lower()
    for sentence in sentences:
        low_s = sentence.lower()
        if any(m in low_s for m in SEMANTIC_PREFERENCE_MARKERS):
            return True, "semantic", sentence[:360]
        if any(m in low_s for m in EPISODIC_CLAIM_MARKERS):
            best_sentence = sentence
            return True, "episodic", best_sentence[:360]

    # Store substantial declarative claims (>45 chars) as episodic commitments.
    if len(best_sentence) >= 45 and not lowered_all.startswith(("what ", "how ", "why ", "can you ", "explain ")):
        return True, "episodic", best_sentence[:360]
    return False, "episodic", ""


def add_memory(
    claim_text: str,
    *,
    workspace_id: str = "default",
    kind: str = "semantic",
    source_chat_id: str | None = None,
    source_message_id: str | None = None,
    is_pinned: bool = False,
    confidence: float = 1.0,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Explicitly store or deduplicate a memory item inside `workspace_id`."""
    cleaned = re.sub(r"\s+", " ", (claim_text or "").strip())
    if not cleaned:
        raise ValueError("Memory claim_text must not be empty.")
    if SECRET_LIKE_PATTERN.search(cleaned):
        raise ValueError("Refusing to store secret/API-key-like token in workspace memory.")
    if kind not in ("episodic", "semantic"):
        raise ValueError(f"Invalid memory kind: {kind!r}")

    vec = compute_term_vector(cleaned)
    polarity, topics = _infer_polarity_and_topics(cleaned)
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as conn:
        existing_rows = conn.execute(
            "SELECT * FROM memories WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT 60",
            (workspace_id,),
        ).fetchall()
        for row in existing_rows:
            if str(row["claim_text"]).strip().lower() == cleaned.lower():
                conn.execute(
                    "UPDATE memories SET updated_at = ?, is_pinned = MAX(is_pinned, ?) WHERE id = ?",
                    (now_iso, 1 if is_pinned else 0, row["id"]),
                )
                conn.commit()
                refreshed = conn.execute("SELECT * FROM memories WHERE id = ?", (row["id"],)).fetchone()
                return dict(refreshed)

        mem_id = f"mem_{uuid.uuid4().hex[:12]}"
        conn.execute(
            """
            INSERT INTO memories (
                id, workspace_id, kind, claim_text, topic_tags_json, stance_polarity,
                token_vector_json, source_chat_id, source_message_id, is_pinned,
                confidence, last_used_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                mem_id,
                workspace_id,
                kind,
                cleaned,
                json.dumps(topics),
                polarity,
                json.dumps(vec),
                source_chat_id,
                source_message_id,
                1 if is_pinned else 0,
                max(0.0, min(1.0, float(confidence))),
                now_iso,
                now_iso,
            ),
        )
        conn.commit()
        created = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
        return dict(created)


def maybe_extract_turn_memory(
    user_text: str,
    *,
    workspace_id: str = "default",
    source_chat_id: str | None = None,
    source_message_id: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any] | None:
    """Automatically extract a memory ONLY when the workspace has `memory_opt_in == 1`."""
    ws = get_workspace(workspace_id, db_path=db_path)
    if ws is None or int(ws.get("memory_opt_in", 0)) != 1:
        return None
    should_store, kind, candidate = classify_candidate_memory(user_text)
    if not should_store or not candidate:
        return None
    return add_memory(
        candidate,
        workspace_id=workspace_id,
        kind=kind,
        source_chat_id=source_chat_id,
        source_message_id=source_message_id,
        confidence=0.85,
        db_path=db_path,
    )


def list_memories(
    workspace_id: str = "default",
    kind: str | None = None,
    limit: int = 100,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return memories for a workspace ordered by pinned status then recency."""
    with get_connection(db_path) as conn:
        if kind in ("episodic", "semantic"):
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE workspace_id = ? AND kind = ?
                ORDER BY is_pinned DESC, updated_at DESC
                LIMIT ?
                """,
                (workspace_id, kind, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE workspace_id = ?
                ORDER BY is_pinned DESC, updated_at DESC
                LIMIT ?
                """,
                (workspace_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]


def update_memory(
    memory_id: str,
    *,
    claim_text: str | None = None,
    kind: str | None = None,
    is_pinned: bool | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Edit text, kind, or pinned status of an existing memory item."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise KeyError(f"Memory {memory_id!r} not found.")
        current = dict(row)

        new_text = re.sub(r"\s+", " ", claim_text.strip()) if claim_text is not None else str(current["claim_text"])
        if not new_text:
            raise ValueError("Memory claim_text must not be empty.")
        if SECRET_LIKE_PATTERN.search(new_text):
            raise ValueError("Refusing to store secret/API-key-like token in workspace memory.")

        new_kind = kind if kind in ("episodic", "semantic") else str(current["kind"])
        new_pin = (1 if is_pinned else 0) if is_pinned is not None else int(current["is_pinned"])
        polarity, topics = _infer_polarity_and_topics(new_text)
        vec = compute_term_vector(new_text)

        conn.execute(
            """
            UPDATE memories
            SET claim_text = ?, kind = ?, is_pinned = ?, stance_polarity = ?,
                topic_tags_json = ?, token_vector_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_text,
                new_kind,
                new_pin,
                polarity,
                json.dumps(topics),
                json.dumps(vec),
                now_iso,
                memory_id,
            ),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return dict(updated)


def delete_memory(memory_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Delete a single memory item."""
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        conn.commit()


def wipe_workspace_memories(workspace_id: str = "default", db_path: str | Path = DEFAULT_DB_PATH) -> int:
    """Delete all memories in `workspace_id` and return deleted row count."""
    with get_connection(db_path) as conn:
        cur = conn.execute("DELETE FROM memories WHERE workspace_id = ?", (workspace_id,))
        conn.commit()
        return int(cur.rowcount)


def retrieve_relevant_memories(
    query_text: str,
    *,
    workspace_id: str = "default",
    top_k: int = 5,
    respect_opt_in: bool = True,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Retrieve top-K relevant memories (pinned + cosine semantic match) when opted in."""
    if respect_opt_in:
        ws = get_workspace(workspace_id, db_path=db_path)
        if ws is None or int(ws.get("memory_opt_in", 0)) != 1:
            return []

    all_mems = list_memories(workspace_id=workspace_id, limit=200, db_path=db_path)
    if not all_mems:
        return []

    q_vec = compute_term_vector(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in all_mems:
        try:
            m_vec = json.loads(item.get("token_vector_json") or "{}")
        except json.JSONDecodeError:
            m_vec = {}
        sim = cosine_similarity(q_vec, m_vec)
        pin_bonus = 0.35 if int(item.get("is_pinned", 0)) == 1 else 0.0
        score = sim + pin_bonus
        if score > 0.05 or int(item.get("is_pinned", 0)) == 1:
            enriched = dict(item)
            enriched["similarity"] = sim
            scored.append((score, enriched))

    scored.sort(key=lambda pair: (pair[0], pair[1].get("updated_at", "")), reverse=True)
    selected = [entry for _, entry in scored[: max(1, int(top_k))]]

    if selected:
        now_iso = datetime.now(timezone.utc).isoformat()
        with get_connection(db_path) as conn:
            for mem in selected:
                conn.execute("UPDATE memories SET last_used_at = ? WHERE id = ?", (now_iso, mem["id"]))
            conn.commit()
    return selected


def detect_workspace_contradiction(
    claim_text: str,
    *,
    workspace_id: str = "default",
    in_thread_user_claims: Sequence[str] = (),
    db_path: str | Path = DEFAULT_DB_PATH,
) -> tuple[bool, str, str | None]:
    """Check `claim_text` against current-thread user turns and (if opted in) workspace memories.

    Returns `(contradiction_detected, explanation_note, conflicting_memory_id_or_none)`.
    """
    ws = get_workspace(workspace_id, db_path=db_path)
    mem_enabled = ws is not None and int(ws.get("memory_opt_in", 0)) == 1

    if mem_enabled:
        candidates = list_memories(workspace_id=workspace_id, limit=120, db_path=db_path)
        for mem in candidates:
            detected, note = detect_contradiction(claim_text, [str(mem["claim_text"])])
            if detected:
                return True, note, str(mem["id"])

    if in_thread_user_claims:
        detected, note = detect_contradiction(claim_text, list(in_thread_user_claims))
        if detected:
            return True, note, None

    return False, "", None
