"""Thread Markdown/JSON export, full-account portable ZIP export, and PII-redacted share cards."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Mapping
import zipfile

from core.db import (
    DEFAULT_DB_PATH,
    get_active_branch_messages,
    get_chat,
    get_entitlement,
    get_usage_rollup,
    list_chats,
    list_critiques,
    list_daily_logs,
    list_trait_habits,
)
from core.memory import list_memories
from core.secrets import redact_secrets

PII_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"\b(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?\b"), "[IP_HOST]"),
    (re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+"), "/home/[USER]"),
)


def scrub_pii_and_secrets(text: str) -> str:
    """Scrub secrets, emails, phone numbers, LAN IPs, and local home paths for public share cards."""
    cleaned = redact_secrets(text or "")
    for pattern, replacement in PII_REDACTION_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def export_chat_markdown(chat_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> str:
    """Export the active conversation branch (plus Dialectic Audits) to clean Markdown."""
    chat = get_chat(chat_id, db_path=db_path)
    if chat is None:
        raise KeyError(f"Chat {chat_id!r} not found.")
    messages = get_active_branch_messages(chat_id, db_path=db_path)

    lines: list[str] = [
        f"# {redact_secrets(str(chat['title']))}",
        "",
        f"- **Mode:** `{chat['mode']}`",
        f"- **Exported:** `{datetime.now(timezone.utc).isoformat()}`",
    ]
    if chat.get("folder"):
        lines.append(f"- **Folder:** `{chat['folder']}`")
    if chat.get("tags"):
        lines.append(f"- **Tags:** {', '.join(chat['tags'])}")
    lines.extend(["", "---", ""])

    for msg in messages:
        role_label = "You" if msg["role"] == "user" else f"Dialectic ({msg.get('mode', chat['mode'])})"
        lines.append(f"### {role_label}")
        if msg.get("attachments"):
            att_names = ", ".join(f"`{a['file_name']}` ({a['kind']})" for a in msg["attachments"])
            lines.append(f"*Attachments:* {att_names}\n")
        lines.append(redact_secrets(str(msg.get("content_md") or "")))
        lines.append("")

        audit = msg.get("audit")
        if isinstance(audit, Mapping):
            lines.extend(
                [
                    "<details>",
                    "<summary>Dialectic Audit Breakdown</summary>",
                    "",
                    f"- **Steelman:** {redact_secrets(str(audit['steelman']))}",
                    f"- **Hidden Assumption:** {redact_secrets(str(audit['hidden_assumption']))}",
                    f"- **Logical Flaw / Bias:** {redact_secrets(str(audit['logical_flaw_or_bias']))}",
                    f"- **Opposing Tradition:** {redact_secrets(str(audit['opposing_tradition']))}",
                    f"- **Counter-Argument:** {redact_secrets(str(audit['blunt_counter_argument']))}",
                    f"- **Falsification Test:** {redact_secrets(str(audit['falsification_test']))}",
                    f"- **Uncomfortable Question:** {redact_secrets(str(audit['uncomfortable_question']))}",
                ]
            )
            if int(audit.get("contradiction_detected", 0)) == 1 and audit.get("contradiction_note"):
                lines.append(f"- **Contradiction Alert:** {redact_secrets(str(audit['contradiction_note']))}")
            lines.extend(["", "</details>", ""])
        lines.extend(["---", ""])

    return "\n".join(lines)


def export_chat_json(chat_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> str:
    """Export thread metadata, active branch messages, and audit structures to redacted JSON."""
    chat = get_chat(chat_id, db_path=db_path)
    if chat is None:
        raise KeyError(f"Chat {chat_id!r} not found.")
    messages = get_active_branch_messages(chat_id, db_path=db_path)
    sanitized_messages: list[dict[str, Any]] = []
    for m in messages:
        copy_m = dict(m)
        copy_m["content_md"] = redact_secrets(str(copy_m.get("content_md") or ""))
        sanitized_messages.append(copy_m)

    payload = {
        "schema_version": "dialectic_os.chat_export.v2",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "chat": chat,
        "messages": sanitized_messages,
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def build_redacted_share_card(
    user_prompt: str,
    assistant_reply: str,
    *,
    audit: Mapping[str, Any] | None = None,
    mode: str = "adversary",
) -> str:
    """Format a compact, PII-scrubbed shareable Dialectic Response Card."""
    clean_prompt = scrub_pii_and_secrets(user_prompt).strip()
    clean_reply = scrub_pii_and_secrets(assistant_reply).strip()
    short_prompt = clean_prompt[:220] + ("…" if len(clean_prompt) > 220 else "")
    short_reply = clean_reply[:480] + ("…" if len(clean_reply) > 480 else "")

    card_lines = [
        f"◈ DIALECTIC · {mode.upper()} CRITIQUE (REDACTED)",
        "────────────────────────────────────────",
        f"Claim: “{short_prompt}”",
        "",
        short_reply,
    ]
    if audit:
        flaw = scrub_pii_and_secrets(str(audit.get("logical_flaw_or_bias", ""))).strip()
        test = scrub_pii_and_secrets(str(audit.get("falsification_test", ""))).strip()
        question = scrub_pii_and_secrets(str(audit.get("uncomfortable_question", ""))).strip()
        card_lines.extend(
            [
                "",
                f"• Primary Flaw: {flaw}",
                f"• Falsification Test: {test}",
                f"• Question: {question}",
            ]
        )
    card_lines.extend(
        [
            "────────────────────────────────────────",
            "Generated locally with Dialectic OS · Anti-Sycophancy AI",
        ]
    )
    return "\n".join(card_lines)


def export_full_user_data_zip(
    target_zip_path: str | Path,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> Path:
    """Create a complete user data portability archive (.zip) for Google Play / GDPR compliance."""
    out = Path(target_zip_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    chats = list_chats(include_archived=True, limit=500, db_path=db_path)

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "chat_count": len(chats),
        "entitlement": get_entitlement(db_path=db_path),
        "usage_7d": get_usage_rollup(days=7, db_path=db_path),
        "note": "BYOK API keys are stored in OS Secure Storage and intentionally excluded from exports.",
    }

    with zipfile.ZipFile(out, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        zf.writestr(
            "memories.json",
            json.dumps(list_memories(limit=1000, db_path=db_path), indent=2, sort_keys=True),
        )
        zf.writestr(
            "epistemic_lab/daily_logs.json",
            json.dumps(list_daily_logs(limit=365, db_path=db_path), indent=2, sort_keys=True),
        )
        zf.writestr(
            "epistemic_lab/trait_habits.json",
            json.dumps(list_trait_habits(db_path=db_path), indent=2, sort_keys=True),
        )
        zf.writestr(
            "epistemic_lab/legacy_critiques.json",
            json.dumps(list_critiques(limit=500, db_path=db_path), indent=2, sort_keys=True),
        )
        for chat in chats:
            cid = str(chat["id"])
            zf.writestr(f"chats/{cid}.md", export_chat_markdown(cid, db_path=db_path))
            zf.writestr(f"chats/{cid}.json", export_chat_json(cid, db_path=db_path))

    return out
