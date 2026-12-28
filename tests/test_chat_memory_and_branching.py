"""Tests for v2 SQLite WAL/FTS5 threads, non-destructive branching, opt-in memory, attachments, and exports."""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest

from core.attachments import stage_attachment
from core.db import (
    create_chat,
    flag_message,
    get_active_branch_messages,
    get_chat,
    init_db,
    insert_message,
    list_chats,
    search_chats,
    set_workspace_memory_opt_in,
    switch_message_branch,
    update_chat,
    upsert_message_audit,
    wipe_all_user_data,
)
from core.exporter import (
    build_redacted_share_card,
    export_chat_json,
    export_chat_markdown,
    export_full_user_data_zip,
)
from core.memory import (
    add_memory,
    detect_workspace_contradiction,
    list_memories,
    maybe_extract_turn_memory,
    retrieve_relevant_memories,
    update_memory,
    wipe_workspace_memories,
)


def test_chat_tree_branching_fts5_search_and_flagging(tmp_path: Path) -> None:
    db_file = tmp_path / "branching.db"
    init_db(db_path=db_file, seed=False)

    chat = create_chat(mode="adversary", folder="Architecture", tags=["sqlite", "wal"], db_path=db_file)
    cid = str(chat["id"])

    # First user message auto-generates a calm title
    u1 = insert_message(
        cid,
        "user",
        "We should migrate our storage layer to embedded SQLite WAL for offline durability.",
        db_path=db_file,
    )
    refreshed_chat = get_chat(cid, db_path=db_file)
    assert refreshed_chat is not None
    assert "We should migrate our storage layer" in refreshed_chat["title"]

    a1 = insert_message(
        cid,
        "assistant",
        "SQLite WAL gives strong single-node ACID reads, provided single-writer batching is enforced.",
        parent_id=str(u1["id"]),
        db_path=db_file,
    )
    upsert_message_audit(
        str(a1["id"]),
        {
            "steelman": "Embedded SQLite removes network hops.",
            "hidden_assumption": "Assumes write concurrency stays single-node.",
            "logical_flaw_or_bias": "Optimism bias",
            "opposing_tradition": "Distributed consensus logs",
            "blunt_counter_argument": "Multi-process NFS mounts corrupt WAL indices.",
            "falsification_test": "Benchmark 50 concurrent writer coroutines under WAL busy_timeout=5000ms.",
            "uncomfortable_question": "What happens if write throughput outgrows one node?",
        },
        db_path=db_file,
    )

    # Branch at root (editing prompt u1 without losing u1 -> a1!)
    u1_branch2 = insert_message(
        cid,
        "user",
        "Actually we want to replace SQLite with six cloud microservices for 200 users.",
        parent_id=None,
        db_path=db_file,
    )
    a1_branch2 = insert_message(
        cid,
        "assistant",
        "Six microservices for 200 users introduces RPC tail latency and deployment overhead with zero scale benefit.",
        parent_id=str(u1_branch2["id"]),
        db_path=db_file,
    )

    active_chain = get_active_branch_messages(cid, db_path=db_file)
    assert [m["id"] for m in active_chain] == [u1_branch2["id"], a1_branch2["id"]]
    assert active_chain[0]["sibling_count"] == 2
    assert active_chain[0]["sibling_index"] == 1

    # Switch back to branch 1 and confirm original assistant reply + audit are intact
    new_leaf = switch_message_branch(cid, str(u1["id"]), db_path=db_file)
    assert new_leaf == str(a1["id"])
    branch1_chain = get_active_branch_messages(cid, db_path=db_file)
    assert [m["id"] for m in branch1_chain] == [u1["id"], a1["id"]]
    assert branch1_chain[1]["audit"]["logical_flaw_or_bias"] == "Optimism bias"

    # Instant FTS5 full-text search finds the thread across either branch
    hits = search_chats("microservices latency", db_path=db_file)
    assert len(hits) == 1
    assert hits[0]["id"] == cid

    # Pin & folder filter
    update_chat(cid, is_pinned=True, db_path=db_file)
    assert len(list_chats(pinned_only=True, folder="Architecture", db_path=db_file)) == 1

    # Flag AI output (Google Play Generative AI policy)
    flagged = flag_message(str(a1["id"]), "inaccurate_claim", db_path=db_file)
    assert flagged["is_flagged"] == 1
    assert flagged["flag_reason"] == "inaccurate_claim"


def test_strict_opt_in_memory_and_contradiction_detection(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    init_db(db_path=db_file, seed=False)

    # Privacy default: memory_opt_in == 0 -> automatic extraction & retrieval do nothing
    extracted_off = maybe_extract_turn_memory(
        "Our policy is that we always enforce local-first offline SQLite storage and never depend on remote-only cloud DBs.",
        db_path=db_file,
    )
    assert extracted_off is None
    assert retrieve_relevant_memories("cloud storage", db_path=db_file) == []

    # Opt in explicitly
    set_workspace_memory_opt_in(True, db_path=db_file)
    saved = maybe_extract_turn_memory(
        "Our policy is that we always enforce local-first offline SQLite storage and never depend on remote-only cloud DBs.",
        db_path=db_file,
    )
    assert saved is not None
    assert saved["kind"] == "semantic"

    # Reject secret-like strings from entering workspace memory
    with pytest.raises(ValueError, match="secret"):
        add_memory("My API key is sk-proj-1234567890abcdefghijklmnop", db_path=db_file)

    # Pin, edit & retrieve via local TF-IDF cosine similarity
    updated = update_memory(str(saved["id"]), is_pinned=True, db_path=db_file)
    assert updated["is_pinned"] == 1
    recalled = retrieve_relevant_memories("offline sqlite database policy", db_path=db_file)
    assert len(recalled) == 1
    assert recalled[0]["id"] == saved["id"]

    # Contradiction check catches reversal against stored workspace memory
    c_hit, c_note, c_mem_id = detect_workspace_contradiction(
        "We should abandon offline storage and move exclusively to a remote-only cloud SaaS database.",
        db_path=db_file,
    )
    assert c_hit is True
    assert c_mem_id == saved["id"]
    assert "cloud" in c_note.lower() or "local" in c_note.lower() or "offline" in c_note.lower()

    assert wipe_workspace_memories(db_path=db_file) == 1
    assert list_memories(db_path=db_file) == []


def test_attachments_redacted_share_card_export_and_full_wipe(tmp_path: Path) -> None:
    db_file = tmp_path / "export.db"
    init_db(db_path=db_file, seed=False)

    # Stage text & image attachments
    note_path = tmp_path / "spec.md"
    note_path.write_text("# Storage Spec\nUse WAL mode with 16 KB alignment.", encoding="utf-8")
    staged_txt = stage_attachment(note_path, db_path=db_file)
    assert staged_txt.kind == "text"
    assert "16 KB alignment" in staged_txt.extracted_text

    img_path = tmp_path / "diagram.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    staged_img = stage_attachment(img_path, db_path=db_file)
    assert staged_img.kind == "image"
    assert len(staged_img.to_base64_data()) > 20

    # PII & secret scrubbing on shareable response card
    card = build_redacted_share_card(
        user_prompt="Email founder@acme.io from /home/prasamaryalll/app or 100.64.12.9:11434 with sk-abcdefghijklmnopqrstuvwxyz1234",
        assistant_reply="Never expose LAN host 192.168.1.44 or +1 (415) 555-0199 in logs.",
        audit={
            "logical_flaw_or_bias": "Optimism bias",
            "falsification_test": "Run secret scan in CI.",
            "uncomfortable_question": "Why was a raw token in your prompt?",
        },
    )
    assert "founder@acme.io" not in card
    assert "prasamaryalll" not in card
    assert "100.64.12.9" not in card
    assert "sk-abcdef" not in card
    assert "555-0199" not in card
    assert "[EMAIL]" in card and "[REDACTED_SECRET]" in card

    # Thread Markdown/JSON export + Full Account ZIP portability + Full Wipe
    chat = create_chat(title="Export Check", db_path=db_file)
    insert_message(str(chat["id"]), "user", "Test export payload", db_path=db_file)
    md_out = export_chat_markdown(str(chat["id"]), db_path=db_file)
    json_out = export_chat_json(str(chat["id"]), db_path=db_file)
    assert "# Export Check" in md_out
    assert "dialectic_os.chat_export.v2" in json_out

    zip_file = tmp_path / "portable.zip"
    export_full_user_data_zip(zip_file, db_path=db_file)
    with zipfile.ZipFile(zip_file) as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert f"chats/{chat['id']}.md" in names

    wipe_counts = wipe_all_user_data(db_file)
    assert wipe_counts["chats"] == 1
    assert list_chats(db_path=db_file) == []
