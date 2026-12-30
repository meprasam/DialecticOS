"""Dialectic OS v2 — Conversation-First Anti-Sycophancy AI Client (Android + Linux + Web).

Architecture:
- Home screen = calm, full-bleed chat feed with adaptive Dark/Light theme and SafeArea padding.
- Minimalist 52px top bar: Drawer toggle, Persona/Mode Pill (`Standard`, `Adversary`, `Socratic`, `Systems`),
  and New Chat button.
- Right-aligned user turns (with non-destructive Edit & Branch `< 1/2 >` navigation) and left-aligned
  assistant Markdown + 1-tap copyable code blocks + collapsible `Dialectic Audit` breakdown drawer.
- Multi-provider streaming router (Hosted SSE Proxy, OS-Keystore BYOK, LAN Ollama, Offline Fallback)
  with 33 ms frame-paced UI updates and instant Stop-Generation cancellation.
- Secondary 'Epistemic Lab' drawer preserving v1 research views (Critique Tester, Daily Stats,
  Trait Forge, Systems/AI-ML Roadmap).
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
import sys
import time
from typing import Any
import uuid

import flet as ft

from core.adversary import (
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    PERSONA_LABELS,
    CritiqueOutcome,
    generate_critique,
    ping_ollama,
    resolve_ollama_host,
    resolve_ollama_model,
)
from core.analytics import evaluate_recovery_guardrail
from core.attachments import StagedAttachment, resolve_attachments_dir, stage_attachment
from core.billing import PlayBillingService
from core.db import (
    CHAT_MODES,
    DEFAULT_DB_PATH,
    add_trait_habit,
    create_chat,
    delete_chat,
    flag_message,
    get_active_branch_messages,
    get_chat,
    get_latest_daily_log,
    get_setting,
    init_db,
    insert_critique,
    insert_message,
    insert_message_attachment,
    list_chats,
    list_critiques,
    list_daily_logs,
    search_chats,
    set_setting,
    set_workspace_memory_opt_in,
    switch_message_branch,
    toggle_trait_habit,
    update_chat,
    update_message,
    update_roadmap_node_status,
    upsert_daily_log,
    upsert_message_audit,
    validate_chat_mode,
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
    delete_memory,
    detect_workspace_contradiction,
    maybe_extract_turn_memory,
    retrieve_relevant_memories,
    update_memory,
    wipe_workspace_memories,
)
from core.providers import ChatTurnRequest, ProviderRouter
from core.secrets import SecureKeyStore
from ui.epistemic_lab import (
    build_lab_critique_view,
    build_lab_daily_stats_view,
    build_lab_habits_view,
    build_lab_roadmap_view,
)
from ui.markdown_blocks import build_collapsible_audit_drawer, render_rich_message_body
from ui.panels import (
    build_memory_vault_panel,
    build_onboarding_card,
    build_settings_and_billing_panel,
    build_thread_drawer_panel,
)
from ui.theme import (
    MODE_BADGE_META,
    STARTER_PROMPTS,
    ThemePalette,
    make_outlined_input,
    resolve_palette,
)

MOBILE_BREAKPOINT_PX = 820.0
STREAM_FRAME_INTERVAL_S = 0.033  # 30 Hz frame coalescing across Python-Dart bridge

SAMPLE_CLAIM_PRESETS: tuple[dict[str, str], ...] = (
    {
        "label": "Leakage Trap",
        "domain": "ml_research",
        "claim": (
            "Since our prompt scored 96% after we tuned it directly on the holdout test set, "
            "we have proven strong generalization and can skip external evaluation."
        ),
    },
    {
        "label": "Integration Shortcut",
        "domain": "systems",
        "claim": (
            "We should skip automated schema migration tests for two months so we can ship "
            "new features twice as fast without regressions."
        ),
    },
    {
        "label": "Survivorship Bias",
        "domain": "strategy",
        "claim": (
            "Three top unicorn startups rewrote their entire stack in microservices before "
            "product-market fit, so doing the same guarantees our launch succeeds."
        ),
    },
)


def is_mobile_layout(page: ft.Page) -> bool:
    """Detect mobile viewport (Android/iOS platform or narrow window < 820px)."""
    if getattr(page, "platform", None) in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS):
        return True
    width = getattr(page, "width", None)
    if width is not None and float(width) < MOBILE_BREAKPOINT_PX:
        return True
    return False


class DialecticOSApp:
    """Main conversation-first controller for Dialectic OS v2."""

    def __init__(
        self,
        page: ft.Page,
        db_path: str | Path = DEFAULT_DB_PATH,
        keystore: SecureKeyStore | None = None,
        router: ProviderRouter | None = None,
    ) -> None:
        self.page = page
        self.db_path = Path(db_path)
        init_db(db_path=self.db_path, seed=True)

        self.keystore = keystore or SecureKeyStore()
        self.router = router or ProviderRouter(keystore=self.keystore, db_path=self.db_path)
        self.billing = PlayBillingService()

        # Register Flet 1.2 async platform services when running on a real Page.
        self._clipboard = ft.Clipboard()
        self._share = ft.Share()
        self._url_launcher = ft.UrlLauncher()
        self._file_picker = ft.FilePicker()
        if hasattr(self.page, "services") and isinstance(getattr(self.page, "services"), list):
            self.page.services.extend(
                [self._clipboard, self._share, self._url_launcher, self._file_picker]
            )

        # Persistent preferences
        self.theme_pref: str = get_setting("THEME_PREF", default="dark", db_path=self.db_path)
        self.active_mode: str = validate_chat_mode(
            get_setting("DEFAULT_CHAT_MODE", default="adversary", db_path=self.db_path)
        )
        self.onboarding_completed: bool = get_setting("ONBOARDING_DONE", default="0", db_path=self.db_path) == "1"
        self.live_ptt_enabled: bool = get_setting("FEATURE_LIVE_PTT", default="0", db_path=self.db_path) == "1"

        # Primary conversational state
        existing_chats = list_chats(limit=1, db_path=self.db_path)
        self.active_chat_id: str | None = str(existing_chats[0]["id"]) if existing_chats else None
        self.drawer_open: bool = not is_mobile_layout(self.page)
        self.active_overlay: str | None = None  # None | 'memory' | 'settings'
        self.thread_search_query: str = ""
        self.active_folder_filter: str | None = None
        self.pinned_only_filter: bool = False
        self.expanded_audits: set[str] = set()
        self.expanded_action_menu_msg_id: str | None = None

        # Streaming, branching & attachment state
        self.is_streaming: bool = False
        self.stream_cancel_event: asyncio.Event | None = None
        self.editing_parent_message_id: str | None = None
        self.editing_branch_banner_text: str = ""
        self.staged_attachments: list[StagedAttachment] = []
        self.dictation_active: bool = False
        self.live_ptt_recording: bool = False
        self.toast_banner_text: str = ""
        self.last_shared_card_text: str = ""

        # Secondary Epistemic Lab compatibility state
        self.epistemic_lab_open: bool = False
        self.selected_index: int = 0
        self.guide_expanded: bool = False
        self.settings_expanded: bool = False
        self.roadmap_filter: str = "All"
        self.sample_presets = SAMPLE_CLAIM_PRESETS
        self.last_outcome: CritiqueOutcome | None = None
        self.ollama_status_message: str = "Ready · Local SQLite WAL active"

        self._init_controls()

    def _palette(self) -> ThemePalette:
        return resolve_palette(self.theme_pref, self.page)

    def _init_controls(self) -> None:
        pal = self._palette()

        # Primary chat composer (auto-growing 1-6 lines, zero-deprecation NoInputBorder)
        self.composer_input = ft.TextField(
            hint_text="Ask anything, or test a claim against zero-flattery critique…",
            multiline=True,
            min_lines=1,
            max_lines=6,
            shift_enter=True,
            expand=True,
            border=ft.NoInputBorder(),
            color=pal.text_primary,
            hint_style=ft.TextStyle(color=pal.text_muted, size=14),
            text_size=14,
            on_submit=lambda _: self.trigger_send_from_ui(),
        )

        # Settings, Routing & Memory inputs
        saved_route = get_setting("ROUTE_PREFERENCE", default="auto", db_path=self.db_path)
        saved_byok_prov = get_setting("BYOK_PROVIDER", default="openai", db_path=self.db_path)
        saved_proxy = get_setting("HOSTED_PROXY_URL", default="", db_path=self.db_path)
        saved_host = get_setting("OLLAMA_HOST", default=DEFAULT_OLLAMA_HOST, db_path=self.db_path)
        saved_model = get_setting("OLLAMA_MODEL", default=DEFAULT_OLLAMA_MODEL, db_path=self.db_path)

        self.route_dropdown = ft.Dropdown(
            label="Routing Mode",
            value=saved_route,
            width=210,
            dense=True,
            options=[
                ft.dropdown.Option("auto", "Auto (BYOK → Proxy → LAN → Offline)"),
                ft.dropdown.Option("hosted_proxy", "Hosted Cloud Proxy"),
                ft.dropdown.Option("byok", "Direct BYOK (OS Keystore)"),
                ft.dropdown.Option("ollama_lan", "Self-Hosted / LAN Ollama"),
                ft.dropdown.Option("offline_fallback", "Strict Offline Local Engine"),
            ],
            on_select=lambda e: self._save_route_pref(str(e.control.value or "auto")),
        )
        self.byok_provider_dropdown = ft.Dropdown(
            label="BYOK Provider",
            value=saved_byok_prov,
            width=175,
            dense=True,
            options=[
                ft.dropdown.Option("openai", "OpenAI"),
                ft.dropdown.Option("anthropic", "Anthropic"),
                ft.dropdown.Option("gemini", "Google Gemini"),
            ],
            on_select=lambda e: set_setting("BYOK_PROVIDER", str(e.control.value or "openai"), db_path=self.db_path),
        )
        self.byok_key_input = make_outlined_input(
            pal,
            label="API Key (saved to OS Keystore)",
            hint_text="sk-... or AIza...",
            password=True,
            can_reveal_password=True,
            expand=True,
        )
        self.proxy_url_input = make_outlined_input(
            pal,
            label="Hosted Proxy Base URL (optional)",
            hint_text="https://api.dialecticos.org",
            value=saved_proxy,
        )
        self.host_input = make_outlined_input(
            pal,
            label="LAN / Tailscale Ollama Host",
            value=saved_host,
            expand=True,
        )
        self.model_input = make_outlined_input(
            pal,
            label="Ollama Model",
            value=saved_model,
            width=180,
        )
        self.manual_memory_input = make_outlined_input(
            pal,
            hint_text="e.g., Never deploy schema migrations without automated rollback & integration tests.",
            multiline=True,
            min_lines=2,
            max_lines=3,
        )

        # Secondary Epistemic Lab inputs (preserved for v1 compatibility & research testing)
        latest_log = get_latest_daily_log(db_path=self.db_path) or {
            "energy_level": "medium",
            "focus_minutes": 150,
            "sleep_hours": 7.5,
            "discomfort_rep_done": 1,
            "notes": "",
        }
        self.claim_input = make_outlined_input(
            pal,
            label="Claim or Decision Under Audit",
            multiline=True,
            min_lines=3,
            max_lines=5,
        )
        self.domain_dropdown = ft.Dropdown(
            label="Domain",
            value="systems",
            width=165,
            dense=True,
            options=[
                ft.dropdown.Option("systems", "Systems"),
                ft.dropdown.Option("ml_research", "ML Research"),
                ft.dropdown.Option("strategy", "Strategy"),
                ft.dropdown.Option("general", "General"),
            ],
        )
        self.energy_dropdown = ft.Dropdown(
            label="Energy State",
            value=str(latest_log.get("energy_level", "medium")),
            width=175,
            dense=True,
            options=[
                ft.dropdown.Option("high", "High"),
                ft.dropdown.Option("medium", "Medium"),
                ft.dropdown.Option("low", "Low (60% Target)"),
            ],
        )
        self.log_energy_dropdown = ft.Dropdown(
            label="Today's Energy",
            value=str(latest_log.get("energy_level", "medium")),
            width=175,
            dense=True,
            options=[
                ft.dropdown.Option("high", "High"),
                ft.dropdown.Option("medium", "Medium"),
                ft.dropdown.Option("low", "Low"),
            ],
        )
        self.log_focus_input = make_outlined_input(
            pal, label="Focus Minutes", value=str(latest_log.get("focus_minutes", 150)), expand=True
        )
        self.log_sleep_input = make_outlined_input(
            pal, label="Sleep Hours", value=str(latest_log.get("sleep_hours", 7.5)), expand=True
        )
        self.log_discomfort_switch = ft.Switch(
            label="Discomfort Rep Completed",
            value=bool(latest_log.get("discomfort_rep_done", 1)),
        )
        self.log_notes_input = make_outlined_input(
            pal, label="Operational Notes", value=str(latest_log.get("notes", ""))
        )
        self.new_habit_title = make_outlined_input(pal, label="Protocol Title", expand=True)
        self.new_habit_category = make_outlined_input(pal, label="Category", value="Cognitive Rigor", width=180)
        self.new_habit_protocol = make_outlined_input(pal, label="Concrete Behavioral Rule")
        self.new_habit_cue = make_outlined_input(pal, label="Anti-Sycophancy Self-Check Question")

    def mount(self) -> None:
        """Configure root page properties and mount the responsive SafeArea tree."""
        self.page.title = "Dialectic"
        self.page.padding = 0
        self.page.on_resize = lambda _: self.render()
        self.render()

    def _safe_update(self) -> None:
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _run_async(self, coro: Any) -> None:
        if hasattr(self.page, "run_task") and callable(getattr(self.page, "run_task")):
            async def _task_wrapper() -> None:
                await coro

            self.page.run_task(_task_wrapper)
        else:
            asyncio.run(coro)

    def show_toast(self, message: str) -> None:
        self.toast_banner_text = message
        self.render()

    # ------------------------------------------------------------------
    # Theme, Onboarding & Navigation Actions
    # ------------------------------------------------------------------

    def cycle_theme(self) -> None:
        order = ("dark", "light", "system")
        next_pref = order[(order.index(self.theme_pref) + 1) % len(order)] if self.theme_pref in order else "dark"
        self.theme_pref = next_pref
        set_setting("THEME_PREF", next_pref, db_path=self.db_path)
        self.render()

    def complete_onboarding(self) -> None:
        self.onboarding_completed = True
        set_setting("ONBOARDING_DONE", "1", db_path=self.db_path)
        self.render()

    def toggle_drawer(self) -> None:
        self.drawer_open = not self.drawer_open
        self.render()

    def open_overlay_panel(self, panel_name: str) -> None:
        self.active_overlay = panel_name
        self.epistemic_lab_open = False
        if is_mobile_layout(self.page):
            self.drawer_open = False
        self.render()

    def close_overlay_panel(self) -> None:
        self.active_overlay = None
        self.render()

    def toggle_epistemic_lab(self, enabled: bool) -> None:
        self.epistemic_lab_open = enabled
        self.active_overlay = None
        if is_mobile_layout(self.page):
            self.drawer_open = False
        self.render()

    def set_active_mode(self, mode: str) -> None:
        valid = validate_chat_mode(mode)
        self.active_mode = valid
        set_setting("DEFAULT_CHAT_MODE", valid, db_path=self.db_path)
        if self.active_chat_id:
            update_chat(self.active_chat_id, mode=valid, db_path=self.db_path)
        self.render()

    # ------------------------------------------------------------------
    # Thread Management, Search & Export
    # ------------------------------------------------------------------

    def list_all_threads(self) -> list[dict[str, Any]]:
        return list_chats(limit=150, db_path=self.db_path)

    def get_filtered_threads(self) -> list[dict[str, Any]]:
        if self.thread_search_query.strip():
            return search_chats(self.thread_search_query, limit=40, db_path=self.db_path)
        return list_chats(
            folder=self.active_folder_filter,
            pinned_only=self.pinned_only_filter,
            limit=100,
            db_path=self.db_path,
        )

    def on_thread_search_change(self, e: Any) -> None:
        self.thread_search_query = str(e.control.value or "")
        self.render()

    def set_thread_filter(self, *, folder: str | None, pinned_only: bool) -> None:
        self.active_folder_filter = folder
        self.pinned_only_filter = pinned_only
        self.render()

    def start_new_chat(self, mode: str | None = None) -> dict[str, Any]:
        chosen_mode = validate_chat_mode(mode or self.active_mode)
        chat = create_chat(mode=chosen_mode, db_path=self.db_path)
        self.active_chat_id = str(chat["id"])
        self.active_mode = chosen_mode
        self.active_overlay = None
        self.epistemic_lab_open = False
        self.editing_parent_message_id = None
        self.editing_branch_banner_text = ""
        if is_mobile_layout(self.page):
            self.drawer_open = False
        self.render()
        return chat

    def open_chat(self, chat_id: str) -> None:
        chat = get_chat(chat_id, db_path=self.db_path)
        if chat is None:
            return
        self.active_chat_id = chat_id
        self.active_mode = validate_chat_mode(str(chat.get("mode", "adversary")))
        self.active_overlay = None
        self.epistemic_lab_open = False
        self.editing_parent_message_id = None
        self.editing_branch_banner_text = ""
        if is_mobile_layout(self.page):
            self.drawer_open = False
        self.render()

    def toggle_pin_chat(self, chat_id: str, pinned: bool) -> None:
        update_chat(chat_id, is_pinned=pinned, db_path=self.db_path)
        self.render()

    def set_chat_folder(self, chat_id: str, folder: str) -> None:
        update_chat(chat_id, folder=folder, db_path=self.db_path)
        self.render()

    def remove_chat(self, chat_id: str) -> None:
        delete_chat(chat_id, db_path=self.db_path)
        if self.active_chat_id == chat_id:
            remaining = list_chats(limit=1, db_path=self.db_path)
            self.active_chat_id = str(remaining[0]["id"]) if remaining else None
        self.render()

    def export_thread(self, chat_id: str, fmt: str = "md") -> Path:
        export_dir = self.db_path.resolve().parent / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        if fmt == "json":
            content = export_chat_json(chat_id, db_path=self.db_path)
            out = export_dir / f"{chat_id}.json"
        else:
            content = export_chat_markdown(chat_id, db_path=self.db_path)
            out = export_dir / f"{chat_id}.md"
        out.write_text(content, encoding="utf-8")
        self.copy_to_clipboard(content, toast=f"Exported & copied {out.name}")
        return out

    # ------------------------------------------------------------------
    # Clipboard, Share, Attachments & Voice Hooks
    # ------------------------------------------------------------------

    def copy_to_clipboard(self, text: str, *, toast: str = "Copied to clipboard") -> None:
        async def _do_copy() -> None:
            try:
                await self._clipboard.set(text)
            except Exception:  # noqa: BLE001
                pass

        if hasattr(self.page, "run_task") and callable(getattr(self.page, "run_task")):
            try:
                self.page.run_task(_do_copy)
            except Exception:  # noqa: BLE001
                pass
        self.show_toast(toast)

    def share_redacted_turn(self, assistant_msg_id: str) -> str:
        if not self.active_chat_id:
            return ""
        chain = get_active_branch_messages(self.active_chat_id, db_path=self.db_path)
        target_msg: dict[str, Any] | None = None
        parent_prompt = ""
        for idx, m in enumerate(chain):
            if str(m["id"]) == assistant_msg_id:
                target_msg = m
                if idx > 0 and chain[idx - 1]["role"] == "user":
                    parent_prompt = str(chain[idx - 1].get("content_md") or "")
                break
        if target_msg is None:
            return ""

        card = build_redacted_share_card(
            user_prompt=parent_prompt,
            assistant_reply=str(target_msg.get("content_md") or ""),
            audit=target_msg.get("audit"),
            mode=str(target_msg.get("mode", self.active_mode)),
        )
        self.last_shared_card_text = card
        self.copy_to_clipboard(card, toast="PII-redacted response card copied & ready to share")

        async def _do_share() -> None:
            try:
                await self._share.share_text(card, title="Dialectic Critique")
            except Exception:  # noqa: BLE001
                pass

        if hasattr(self.page, "run_task") and callable(getattr(self.page, "run_task")):
            try:
                self.page.run_task(_do_share)
            except Exception:  # noqa: BLE001
                pass
        return card

    def open_external_link(self, url: str) -> None:
        async def _launch() -> None:
            try:
                await self._url_launcher.launch_url(url)
            except Exception:  # noqa: BLE001
                pass

        if hasattr(self.page, "run_task") and callable(getattr(self.page, "run_task")):
            try:
                self.page.run_task(_launch)
            except Exception:  # noqa: BLE001
                pass
        self.show_toast(f"Link: {url}")

    def pick_attachments_from_ui(self) -> None:
        async def _pick() -> None:
            try:
                picked = await self._file_picker.pick_files(
                    dialog_title="Attach image, PDF, or text file",
                    allow_multiple=True,
                    with_data=True,
                )
            except Exception as exc:  # noqa: BLE001
                self.show_toast(f"File picker unavailable: {exc}")
                return

            for item in picked or []:
                try:
                    file_path = getattr(item, "path", None)
                    raw_bytes = getattr(item, "bytes", None)
                    if file_path and Path(file_path).exists():
                        staged = stage_attachment(file_path, db_path=self.db_path)
                    elif raw_bytes:
                        tmp_dest = resolve_attachments_dir(self.db_path) / f"upload_{getattr(item, 'name', 'file.txt')}"
                        tmp_dest.write_bytes(bytes(raw_bytes))
                        staged = stage_attachment(tmp_dest, db_path=self.db_path)
                    else:
                        continue
                    self.staged_attachments.append(staged)
                except Exception as exc:  # noqa: BLE001
                    self.show_toast(str(exc))
            self.render()

        self._run_async(_pick())

    def remove_staged_attachment(self, sha256: str) -> None:
        self.staged_attachments = [a for a in self.staged_attachments if a.sha256 != sha256]
        self.render()

    def toggle_voice_dictation(self) -> None:
        self.dictation_active = not self.dictation_active
        if self.dictation_active:
            self.show_toast("Voice dictation active · Speak now (or tap mic again to finish)")
        else:
            self.show_toast("Voice dictation stopped")

    def toggle_live_ptt_flag(self) -> None:
        self.live_ptt_enabled = not self.live_ptt_enabled
        set_setting("FEATURE_LIVE_PTT", "1" if self.live_ptt_enabled else "0", db_path=self.db_path)
        self.render()

    def toggle_live_ptt_session(self) -> None:
        self.live_ptt_recording = not self.live_ptt_recording
        self.show_toast(
            "Live push-to-talk listening…" if self.live_ptt_recording else "Live push-to-talk paused"
        )

    # ------------------------------------------------------------------
    # Conversational Streaming, Stop, Regenerate & Branching
    # ------------------------------------------------------------------

    def toggle_audit_drawer(self, message_id: str) -> None:
        if message_id in self.expanded_audits:
            self.expanded_audits.discard(message_id)
        else:
            self.expanded_audits.add(message_id)
        self.render()

    def toggle_message_action_sheet(self, message_id: str) -> None:
        if self.expanded_action_menu_msg_id == message_id:
            self.expanded_action_menu_msg_id = None
        else:
            self.expanded_action_menu_msg_id = message_id
        self.render()

    def stop_generation(self) -> None:
        if self.stream_cancel_event is not None:
            self.stream_cancel_event.set()
        self.is_streaming = False
        self.render()

    def begin_edit_and_branch(self, user_message_id: str) -> None:
        if not self.active_chat_id:
            return
        chain = get_active_branch_messages(self.active_chat_id, db_path=self.db_path)
        for m in chain:
            if str(m["id"]) == user_message_id and m["role"] == "user":
                self.editing_parent_message_id = m.get("parent_id")
                self.composer_input.value = str(m.get("content_md") or "")
                self.editing_branch_banner_text = "Editing prompt as a new branch (prior history preserved)"
                self.render()
                return

    def cancel_edit_branch(self) -> None:
        self.editing_parent_message_id = None
        self.editing_branch_banner_text = ""
        self.composer_input.value = ""
        self.render()

    def navigate_branch(self, sibling_message_id: str) -> None:
        if not self.active_chat_id:
            return
        switch_message_branch(self.active_chat_id, sibling_message_id, db_path=self.db_path)
        self.render()

    def report_ai_message(self, message_id: str, reason: str = "inaccurate_or_harmful") -> None:
        flag_message(message_id, reason=reason, db_path=self.db_path)
        self.expanded_action_menu_msg_id = None
        self.show_toast("AI response flagged & collapsed")

    def use_starter_prompt(self, item: dict[str, str]) -> None:
        self.set_active_mode(item.get("mode", "adversary"))
        self.composer_input.value = item.get("prompt", "")
        self.complete_onboarding()
        self.trigger_send_from_ui()

    def trigger_send_from_ui(self) -> None:
        if self.is_streaming:
            self.stop_generation()
            return
        text = (self.composer_input.value or "").strip()
        if not text and not self.staged_attachments:
            return
        self._run_async(self.send_chat_message_async(text))

    def regenerate_assistant_turn(self, assistant_message_id: str) -> None:
        if self.is_streaming or not self.active_chat_id:
            return
        chain = get_active_branch_messages(self.active_chat_id, db_path=self.db_path)
        for idx, m in enumerate(chain):
            if str(m["id"]) == assistant_message_id and idx > 0 and chain[idx - 1]["role"] == "user":
                user_msg = chain[idx - 1]
                self._run_async(
                    self._generate_assistant_reply_for_user_msg(
                        chat_id=self.active_chat_id,
                        user_msg=user_msg,
                        prior_chain=chain[:idx],
                    )
                )
                return

    def send_chat_message_sync(self, prompt_text: str) -> dict[str, Any] | None:
        """Synchronous convenience wrapper for deterministic offline `pytest` verification."""
        return asyncio.run(self.send_chat_message_async(prompt_text))

    async def send_chat_message_async(self, prompt_text: str) -> dict[str, Any] | None:
        """Persist user turn (+ staged attachments), extract opt-in memory, and stream assistant reply."""
        clean_text = (prompt_text or "").strip()
        if not clean_text and not self.staged_attachments:
            return None
        if not clean_text:
            clean_text = "Analyze the attached file(s)."

        if not self.onboarding_completed:
            self.onboarding_completed = True
            set_setting("ONBOARDING_DONE", "1", db_path=self.db_path)

        if not self.active_chat_id or get_chat(self.active_chat_id, db_path=self.db_path) is None:
            created = create_chat(mode=self.active_mode, db_path=self.db_path)
            self.active_chat_id = str(created["id"])

        chat_id = self.active_chat_id
        current_chain = get_active_branch_messages(chat_id, db_path=self.db_path)

        if self.editing_branch_banner_text:
            parent_id = self.editing_parent_message_id
            prior_chain = [m for m in current_chain if m["id"] != parent_id] if parent_id is None else []
            if parent_id is not None:
                cutoff_chain: list[dict[str, Any]] = []
                for m in current_chain:
                    cutoff_chain.append(m)
                    if str(m["id"]) == parent_id:
                        break
                prior_chain = cutoff_chain
        else:
            parent_id = str(current_chain[-1]["id"]) if current_chain else None
            prior_chain = current_chain

        self.composer_input.value = ""
        self.editing_parent_message_id = None
        self.editing_branch_banner_text = ""

        user_msg = insert_message(
            chat_id,
            "user",
            clean_text,
            parent_id=parent_id,
            mode=self.active_mode,
            db_path=self.db_path,
        )

        attachments_for_turn = list(self.staged_attachments)
        self.staged_attachments.clear()
        serialized_atts: list[dict[str, Any]] = []
        for att in attachments_for_turn:
            saved_att = insert_message_attachment(
                str(user_msg["id"]),
                kind=att.kind,
                file_name=att.file_name,
                mime_type=att.mime_type,
                byte_size=att.byte_size,
                sha256=att.sha256,
                local_rel_path=att.local_rel_path,
                extracted_text=att.extracted_text,
                db_path=self.db_path,
            )
            payload_att = dict(saved_att)
            if att.kind == "image":
                payload_att["base64_data"] = att.to_base64_data()
            serialized_atts.append(payload_att)

        user_msg["attachments"] = serialized_atts
        return await self._generate_assistant_reply_for_user_msg(
            chat_id=chat_id,
            user_msg=user_msg,
            prior_chain=[*prior_chain, user_msg],
        )

    async def _generate_assistant_reply_for_user_msg(
        self,
        *,
        chat_id: str,
        user_msg: dict[str, Any],
        prior_chain: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Stream assistant tokens at 30 Hz frame pacing, store audit breakdown, and update memory."""
        prompt_text = str(user_msg.get("content_md") or "")
        in_thread_prior_user_claims = [
            str(m.get("content_md") or "")
            for m in prior_chain[:-1]
            if m.get("role") == "user" and str(m.get("content_md") or "").strip()
        ]

        # 1. Contradiction & relevant memory retrieval BEFORE extracting current turn into memory
        c_detected, c_note, c_mem_id = detect_workspace_contradiction(
            prompt_text,
            workspace_id="default",
            in_thread_user_claims=in_thread_prior_user_claims,
            db_path=self.db_path,
        )
        mem_context = retrieve_relevant_memories(
            prompt_text,
            workspace_id="default",
            top_k=5,
            respect_opt_in=True,
            db_path=self.db_path,
        )
        combined_priors = [str(m["claim_text"]) for m in mem_context] + in_thread_prior_user_claims

        # Operational energy recovery guardrail check from latest daily check-in
        logs = list_daily_logs(limit=7, db_path=self.db_path)
        guardrail = None
        if logs:
            latest = logs[-1]
            guardrail = evaluate_recovery_guardrail(
                energy_level=str(latest["energy_level"]),
                sleep_hours=float(latest["sleep_hours"]),
                recent_logs=logs[:-1],
            )

        assistant_placeholder = insert_message(
            chat_id,
            "assistant",
            "",
            parent_id=str(user_msg["id"]),
            status="streaming",
            mode=self.active_mode,
            db_path=self.db_path,
        )
        assistant_id = str(assistant_placeholder["id"])

        self.is_streaming = True
        self.stream_cancel_event = asyncio.Event()
        self.render()

        route_pref = get_setting("ROUTE_PREFERENCE", default="auto", db_path=self.db_path)
        byok_prov = get_setting("BYOK_PROVIDER", default="openai", db_path=self.db_path)
        proxy_url = get_setting("HOSTED_PROXY_URL", default="", db_path=self.db_path)
        ollama_host = get_setting("OLLAMA_HOST", default=DEFAULT_OLLAMA_HOST, db_path=self.db_path)
        ollama_model = get_setting("OLLAMA_MODEL", default=DEFAULT_OLLAMA_MODEL, db_path=self.db_path)

        turn_req = ChatTurnRequest(
            request_id=f"req_{uuid.uuid4().hex[:12]}",
            user_prompt=prompt_text,
            mode=self.active_mode,
            messages=[
                {"role": str(m["role"]), "content": str(m.get("content_md") or "")}
                for m in prior_chain
            ],
            memory_context=mem_context,
            attachments=list(user_msg.get("attachments") or []),
            route_preference=route_pref,
            byok_provider=byok_prov,
            model_override=ollama_model if route_pref in ("auto", "ollama_lan") else None,
            proxy_url=proxy_url or None,
            ollama_host=ollama_host,
            include_audit=(self.active_mode != "standard"),
            guardrail=guardrail,
            chat_id=chat_id,
            message_id=assistant_id,
        )

        buffer_chunks: list[str] = []
        meta_info: dict[str, Any] = {}
        usage_info: dict[str, Any] = {}
        audit_info: dict[str, Any] | None = None
        err_info: dict[str, Any] | None = None
        finish_reason = "stop"
        last_frame_ts = time.monotonic()

        async for event in self.router.stream_turn(
            turn_req,
            prior_claims=combined_priors,
            contradiction_detected=c_detected,
            contradiction_note=c_note,
            cancel_event=self.stream_cancel_event,
        ):
            if event.event == "meta":
                meta_info = dict(event.data)
            elif event.event == "delta":
                buffer_chunks.append(str(event.data.get("text") or ""))
                now_ts = time.monotonic()
                if now_ts - last_frame_ts >= STREAM_FRAME_INTERVAL_S:
                    last_frame_ts = now_ts
                    update_message(
                        assistant_id,
                        content_md="".join(buffer_chunks),
                        status="streaming",
                        db_path=self.db_path,
                    )
                    self.render()
            elif event.event == "audit":
                audit_info = dict(event.data)
            elif event.event == "usage":
                usage_info = dict(event.data)
            elif event.event == "error":
                err_info = dict(event.data)
            elif event.event == "done":
                finish_reason = str(event.data.get("finish_reason", "stop"))

        final_text = "".join(buffer_chunks).strip()
        if err_info and not final_text:
            final_text = f"**Error ({err_info.get('code', 'ERROR')}):** {err_info.get('message', 'Request failed.')}"
            final_status = "error"
        elif finish_reason == "cancelled":
            final_status = "stopped"
            if not final_text:
                final_text = "*(Generation stopped)*"
        else:
            final_status = "complete"

        finalized = update_message(
            assistant_id,
            content_md=final_text,
            status=final_status,
            error_code=str(err_info.get("code")) if err_info else None,
            route=str(meta_info.get("route") or route_pref),
            provider=str(meta_info.get("provider") or ""),
            model_id=str(meta_info.get("model_id") or ""),
            prompt_hash=meta_info.get("prompt_hash"),
            schema_hash=meta_info.get("schema_hash"),
            ttft_ms=usage_info.get("ttft_ms"),
            latency_ms=usage_info.get("latency_ms"),
            prompt_tokens=int(usage_info.get("prompt_tokens") or 0),
            completion_tokens=int(usage_info.get("completion_tokens") or 0),
            db_path=self.db_path,
        )

        if audit_info and all(
            k in audit_info
            for k in (
                "steelman",
                "hidden_assumption",
                "logical_flaw_or_bias",
                "opposing_tradition",
                "blunt_counter_argument",
                "falsification_test",
                "uncomfortable_question",
            )
        ):
            upsert_message_audit(
                assistant_id,
                audit_info,
                contradiction_detected=bool(audit_info.get("contradiction_detected", c_detected)),
                contradiction_memory_id=c_mem_id,
                contradiction_note=str(audit_info.get("contradiction_note") or c_note),
                energy_guardrail_active=bool(guardrail and guardrail.triggered),
                is_offline_fallback=bool(meta_info.get("is_offline_fallback", False)),
                db_path=self.db_path,
            )

        # Extract memory AFTER contradiction check so current turn never self-contradicts
        maybe_extract_turn_memory(
            prompt_text,
            workspace_id="default",
            source_chat_id=chat_id,
            source_message_id=str(user_msg["id"]),
            db_path=self.db_path,
        )

        self.is_streaming = False
        self.stream_cancel_event = None
        self.render()
        return finalized

    # ------------------------------------------------------------------
    # Memory Vault, Keystore, Billing & Privacy Handlers
    # ------------------------------------------------------------------

    def toggle_workspace_memory(self, opt_in: bool) -> None:
        set_workspace_memory_opt_in(opt_in, workspace_id="default", db_path=self.db_path)
        self.show_toast("Workspace memory enabled" if opt_in else "Workspace memory disabled (strict private mode)")

    def handle_add_manual_memory(self) -> None:
        txt = (self.manual_memory_input.value or "").strip()
        if not txt:
            return
        try:
            add_memory(txt, workspace_id="default", kind="semantic", is_pinned=True, db_path=self.db_path)
            self.manual_memory_input.value = ""
            self.show_toast("Pinned commitment saved to local SQLite memory")
        except ValueError as exc:
            self.show_toast(str(exc))

    def handle_pin_memory(self, memory_id: str, pinned: bool) -> None:
        update_memory(memory_id, is_pinned=pinned, db_path=self.db_path)
        self.render()

    def handle_delete_memory(self, memory_id: str) -> None:
        delete_memory(memory_id, db_path=self.db_path)
        self.render()

    def handle_wipe_memories(self) -> None:
        removed = wipe_workspace_memories("default", db_path=self.db_path)
        self.show_toast(f"Wiped {removed} workspace memories")

    def _save_route_pref(self, route: str) -> None:
        set_setting("ROUTE_PREFERENCE", route, db_path=self.db_path)
        self.render()

    def save_byok_key_from_ui(self) -> None:
        prov = str(self.byok_provider_dropdown.value or "openai")
        raw_key = (self.byok_key_input.value or "").strip()
        if not raw_key:
            self.show_toast("Paste an API key first")
            return
        self.keystore.set_byok_key(prov, raw_key)
        self.byok_key_input.value = ""
        set_setting("BYOK_PROVIDER", prov, db_path=self.db_path)
        self.show_toast(f"{prov.title()} key stored in OS Secure Keystore (never in SQLite)")

    def clear_byok_key(self, provider: str) -> None:
        self.keystore.delete_byok_key(provider)
        self.show_toast(f"Removed {provider.title()} key from OS Keystore")

    def save_ollama_settings(self) -> None:
        host = resolve_ollama_host(self.host_input.value)
        model = resolve_ollama_model(self.model_input.value)
        proxy = (self.proxy_url_input.value or "").strip().rstrip("/")
        self.host_input.value = host
        self.model_input.value = model
        set_setting("OLLAMA_HOST", host, db_path=self.db_path)
        set_setting("OLLAMA_MODEL", model, db_path=self.db_path)
        set_setting("HOSTED_PROXY_URL", proxy, db_path=self.db_path)
        self.ollama_status_message = f"Saved · Ollama={host} ({model})" + (f" · Proxy={proxy}" if proxy else "")
        self.render()

    def check_ollama_ping(self) -> None:
        ok, detail = ping_ollama(self.host_input.value, timeout=1.8)
        self.ollama_status_message = detail
        self.show_toast(detail if ok else f"Offline fallback ready · {detail}")

    def handle_play_subscribe(self, product_id: str) -> dict[str, Any]:
        res = self.billing.purchase_subscription(product_id, db_path=self.db_path)
        self.show_toast(str(res.get("message") or f"Subscription status: {res.get('status')}"))
        return res

    def handle_export_full_zip(self) -> Path:
        out_path = self.db_path.resolve().parent / "exports" / "dialectic_os_data_export.zip"
        export_full_user_data_zip(out_path, db_path=self.db_path)
        self.show_toast(f"Exported portable ZIP archive: {out_path.name}")
        return out_path

    def handle_wipe_all_data(self) -> None:
        self.keystore.wipe_all_secrets()
        wipe_all_user_data(self.db_path, reseed_research_defaults=False)
        self.active_chat_id = None
        self.onboarding_completed = False
        self.active_overlay = None
        self.show_toast("All local chats, memories, usage logs, and OS keystore tokens deleted.")

    # ------------------------------------------------------------------
    # Secondary Epistemic Lab Handlers (v1 / AGENTS.md Backwards Compat)
    # ------------------------------------------------------------------

    def _toggle_guide(self) -> None:
        self.guide_expanded = not self.guide_expanded
        self.render()

    def _toggle_settings(self) -> None:
        self.settings_expanded = not self.settings_expanded
        self.active_overlay = "settings" if self.settings_expanded else None
        self.render()

    def select_view(self, index: int) -> None:
        self.selected_index = int(index)
        self.epistemic_lab_open = True
        self.active_overlay = None
        self.render()

    def build_navigation_rail(self) -> ft.NavigationRail:
        return ft.NavigationRail(
            selected_index=self.selected_index,
            label_type=ft.NavigationRailLabelType.ALL,
            min_width=84,
            on_change=lambda e: self.select_view(int(e.control.selected_index or 0)),
            destinations=[
                ft.NavigationRailDestination(icon=ft.Icons.BOLT_OUTLINED, selected_icon=ft.Icons.BOLT, label="Critique"),
                ft.NavigationRailDestination(icon=ft.Icons.INSIGHTS_OUTLINED, selected_icon=ft.Icons.INSIGHTS, label="Stats"),
                ft.NavigationRailDestination(icon=ft.Icons.CHECKLIST_OUTLINED, selected_icon=ft.Icons.CHECKLIST, label="Habits"),
                ft.NavigationRailDestination(icon=ft.Icons.ACCOUNT_TREE_OUTLINED, selected_icon=ft.Icons.ACCOUNT_TREE, label="Roadmap"),
            ],
        )

    def build_navigation_bar(self) -> ft.NavigationBar:
        return ft.NavigationBar(
            selected_index=self.selected_index,
            on_change=lambda e: self.select_view(int(e.control.selected_index or 0)),
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.BOLT_OUTLINED, selected_icon=ft.Icons.BOLT, label="Critique"),
                ft.NavigationBarDestination(icon=ft.Icons.INSIGHTS_OUTLINED, selected_icon=ft.Icons.INSIGHTS, label="Stats"),
                ft.NavigationBarDestination(icon=ft.Icons.CHECKLIST_OUTLINED, selected_icon=ft.Icons.CHECKLIST, label="Habits"),
                ft.NavigationBarDestination(icon=ft.Icons.ACCOUNT_TREE_OUTLINED, selected_icon=ft.Icons.ACCOUNT_TREE, label="Roadmap"),
            ],
        )

    def build_active_view(self) -> ft.ListView:
        pal = self._palette()
        if self.selected_index == 1:
            return build_lab_daily_stats_view(self, pal)
        if self.selected_index == 2:
            return build_lab_habits_view(self, pal)
        if self.selected_index == 3:
            return build_lab_roadmap_view(self, pal)
        return build_lab_critique_view(self, pal)

    def load_preset_claim(self, preset: dict[str, str], auto_run: bool = False) -> None:
        self.claim_input.value = preset.get("claim", "")
        self.domain_dropdown.value = preset.get("domain", "general")
        if auto_run:
            self.execute_critique()
        else:
            self.render()

    def clear_claim_input(self) -> None:
        self.claim_input.value = ""
        self.render()

    def execute_critique(self, force_offline: bool = False) -> CritiqueOutcome | None:
        claim = (self.claim_input.value or "").strip()
        if not claim:
            return None
        domain = str(self.domain_dropdown.value or "general")
        energy = str(self.energy_dropdown.value or "medium")
        prior_claims = [str(c["claim_text"]) for c in list_critiques(limit=15, db_path=self.db_path)]
        logs = list_daily_logs(limit=7, db_path=self.db_path)
        sleep_h = float(logs[-1]["sleep_hours"]) if logs else 7.5
        guardrail = evaluate_recovery_guardrail(energy, sleep_h, recent_logs=logs[:-1])

        outcome = generate_critique(
            claim_text=claim,
            context_domain=domain,
            energy_level=energy,
            prior_claims=prior_claims,
            guardrail=guardrail,
            ollama_host=get_setting("OLLAMA_HOST", default=DEFAULT_OLLAMA_HOST, db_path=self.db_path),
            model_id=get_setting("OLLAMA_MODEL", default=DEFAULT_OLLAMA_MODEL, db_path=self.db_path),
            force_offline=force_offline,
        )
        insert_critique(
            claim_text=claim,
            critique_fields=outcome.critique.model_dump(),
            model_id=outcome.model_id,
            context_domain=domain,
            energy_level=energy,
            mode=outcome.mode,
            contradiction_detected=outcome.contradiction_detected,
            contradiction_note=outcome.contradiction_note,
            is_offline_fallback=outcome.is_offline_fallback,
            db_path=self.db_path,
        )
        self.last_outcome = outcome
        self.render()
        return outcome

    def save_daily_telemetry(self) -> None:
        try:
            focus = int(float(self.log_focus_input.value or 0))
            sleep_h = float(self.log_sleep_input.value or 7.5)
        except ValueError:
            return
        upsert_daily_log(
            log_date=date.today().isoformat(),
            energy_level=str(self.log_energy_dropdown.value or "medium"),
            focus_minutes=focus,
            discomfort_rep_done=bool(self.log_discomfort_switch.value),
            sleep_hours=sleep_h,
            notes=str(self.log_notes_input.value or ""),
            db_path=self.db_path,
        )
        self.render()

    def handle_habit_toggle(self, habit_id: int, completed: bool) -> None:
        toggle_trait_habit(habit_id, completed, db_path=self.db_path)
        self.render()

    def handle_add_habit(self) -> None:
        title = (self.new_habit_title.value or "").strip()
        proto = (self.new_habit_protocol.value or "").strip()
        cue = (self.new_habit_cue.value or "").strip()
        if not (title and proto and cue):
            return
        add_trait_habit(
            title=title,
            trait_category=str(self.new_habit_category.value or "Cognitive Rigor"),
            protocol=proto,
            anti_sycophancy_cue=cue,
            db_path=self.db_path,
        )
        self.new_habit_title.value = ""
        self.new_habit_protocol.value = ""
        self.new_habit_cue.value = ""
        self.render()

    def set_roadmap_filter(self, track: str) -> None:
        self.roadmap_filter = track
        self.render()

    def cycle_roadmap_status(self, node_id: int, status: str) -> None:
        update_roadmap_node_status(node_id, status, db_path=self.db_path)
        self.render()

    # ------------------------------------------------------------------
    # Conversational View Builders (Top Bar, Chat Feed, Composer)
    # ------------------------------------------------------------------

    def _build_top_bar(self, pal: ThemePalette) -> ft.Container:
        mode_label, mode_color = MODE_BADGE_META.get(self.active_mode, ("Adversary", pal.adversary))
        route_pref = get_setting("ROUTE_PREFERENCE", default="auto", db_path=self.db_path)
        route_short = {
            "auto": "Auto",
            "hosted_proxy": "Cloud",
            "byok": "BYOK",
            "ollama_lan": "LAN",
            "offline_fallback": "Local",
        }.get(route_pref, "Auto")

        mode_pill = ft.PopupMenuButton(
            tooltip="Switch reasoning persona",
            items=[
                ft.PopupMenuItem(
                    content=PERSONA_LABELS[m],
                    on_click=lambda _, target=m: self.set_active_mode(target),
                )
                for m in CHAT_MODES
            ],
            content=ft.Container(
                padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                border_radius=18,
                bgcolor=pal.elevated,
                border=ft.Border.all(1, pal.border_strong),
                content=ft.Row(
                    spacing=7,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Container(width=8, height=8, border_radius=4, bgcolor=mode_color),
                        ft.Text(mode_label, size=12.5, weight=ft.FontWeight.W_600, color=pal.text_primary),
                        ft.Text(f"· {route_short}", size=11, color=pal.text_muted),
                        ft.Icon(ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED, size=16, color=pal.text_muted),
                    ],
                ),
            ),
        )

        return ft.Container(
            height=54,
            padding=ft.Padding.symmetric(horizontal=12),
            bgcolor=pal.bg,
            border=ft.Border.only(bottom=ft.BorderSide(1, pal.border)),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.IconButton(
                        icon=ft.Icons.MENU_ROUNDED,
                        icon_size=20,
                        icon_color=pal.text_primary,
                        tooltip="Toggle threads drawer",
                        on_click=lambda _: self.toggle_drawer(),
                    ),
                    mode_pill,
                    ft.Row(
                        spacing=2,
                        tight=True,
                        controls=[
                            ft.IconButton(
                                icon=ft.Icons.LIGHT_MODE_OUTLINED if pal.is_dark else ft.Icons.DARK_MODE_OUTLINED,
                                icon_size=18,
                                icon_color=pal.text_secondary,
                                tooltip=f"Theme: {self.theme_pref}",
                                on_click=lambda _: self.cycle_theme(),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.PSYCHOLOGY_ALT_OUTLINED,
                                icon_size=19,
                                icon_color=pal.text_secondary,
                                tooltip="Workspace Memory Vault",
                                on_click=lambda _: self.open_overlay_panel("memory"),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.EDIT_SQUARE,
                                icon_size=18,
                                icon_color=pal.accent,
                                tooltip="New Chat",
                                on_click=lambda _: self.start_new_chat(),
                            ),
                        ],
                    ),
                ],
            ),
        )

    def _build_branch_switcher(self, msg: dict[str, Any], pal: ThemePalette) -> ft.Control | None:
        total = int(msg.get("sibling_count", 1))
        if total <= 1:
            return None
        idx = int(msg.get("sibling_index", 0))
        siblings: list[str] = list(msg.get("sibling_ids") or [])
        prev_id = siblings[idx - 1] if idx > 0 else None
        next_id = siblings[idx + 1] if idx + 1 < total else None

        return ft.Row(
            spacing=2,
            tight=True,
            controls=[
                ft.IconButton(
                    icon=ft.Icons.CHEVRON_LEFT_ROUNDED,
                    icon_size=15,
                    disabled=prev_id is None,
                    on_click=lambda _, pid=prev_id: self.navigate_branch(pid) if pid else None,
                ),
                ft.Text(f"{idx + 1}/{total}", size=11, font_family="monospace", color=pal.text_muted),
                ft.IconButton(
                    icon=ft.Icons.CHEVRON_RIGHT_ROUNDED,
                    icon_size=15,
                    disabled=next_id is None,
                    on_click=lambda _, nid=next_id: self.navigate_branch(nid) if nid else None,
                ),
            ],
        )

    def _build_message_tile(self, msg: dict[str, Any], pal: ThemePalette) -> ft.Control:
        mid = str(msg["id"])
        role = str(msg["role"])
        content = str(msg.get("content_md") or "")
        branch_nav = self._build_branch_switcher(msg, pal)

        if role == "user":
            att_chips = [
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                    border_radius=8,
                    bgcolor=pal.elevated,
                    content=ft.Row(
                        spacing=5,
                        tight=True,
                        controls=[
                            ft.Icon(
                                ft.Icons.IMAGE_OUTLINED if a["kind"] == "image" else ft.Icons.DESCRIPTION_OUTLINED,
                                size=13,
                                color=pal.accent,
                            ),
                            ft.Text(
                                str(a["file_name"]),
                                size=11.5,
                                color=pal.text_secondary,
                            ),
                        ],
                    ),
                )
                for a in (msg.get("attachments") or [])
            ]
            footer_controls: list[ft.Control] = [
                ft.IconButton(
                    icon=ft.Icons.EDIT_OUTLINED,
                    icon_size=14,
                    icon_color=pal.text_muted,
                    tooltip="Edit & branch prompt",
                    on_click=lambda _, target=mid: self.begin_edit_and_branch(target),
                ),
                ft.IconButton(
                    icon=ft.Icons.CONTENT_COPY_ROUNDED,
                    icon_size=14,
                    icon_color=pal.text_muted,
                    tooltip="Copy prompt",
                    on_click=lambda _, txt=content: self.copy_to_clipboard(txt),
                ),
            ]
            if branch_nav is not None:
                footer_controls.append(branch_nav)

            bubble = ft.Container(
                padding=ft.Padding.symmetric(horizontal=15, vertical=11),
                border_radius=18,
                bgcolor=pal.user_bubble,
                border=ft.Border.all(1, pal.border),
                max_width=640,
                content=ft.Column(
                    spacing=6,
                    tight=True,
                    controls=[
                        *( [ft.Row(spacing=6, wrap=True, controls=att_chips)] if att_chips else [] ),
                        ft.Text(content, size=14, selectable=True, color=pal.text_primary),
                    ],
                ),
            )
            return ft.Column(
                spacing=2,
                horizontal_alignment=ft.CrossAxisAlignment.END,
                controls=[
                    ft.Row(alignment=ft.MainAxisAlignment.END, controls=[bubble]),
                    ft.Row(alignment=ft.MainAxisAlignment.END, spacing=0, controls=footer_controls),
                ],
            )

        # Assistant Turn (left-aligned calm editorial flow)
        if int(msg.get("is_flagged", 0)) == 1:
            return ft.Container(
                padding=10,
                border_radius=10,
                bgcolor=pal.surface,
                border=ft.Border.all(1, pal.border),
                content=ft.Row(
                    spacing=6,
                    tight=True,
                    controls=[
                        ft.Icon(ft.Icons.FLAG_OUTLINED, size=14, color=pal.text_muted),
                        ft.Text(
                            "Response hidden after user report.",
                            size=12,
                            italic=True,
                            color=pal.text_muted,
                        ),
                    ],
                ),
            )

        is_stream = msg.get("status") == "streaming"
        rich_body = render_rich_message_body(
            content,
            pal,
            on_copy_code=lambda code_txt: self.copy_to_clipboard(code_txt, toast="Code block copied"),
            is_streaming=is_stream,
        )

        stack_items: list[ft.Control] = [rich_body]
        audit_data = msg.get("audit")
        if audit_data:
            stack_items.append(
                build_collapsible_audit_drawer(
                    mid,
                    audit_data,
                    pal,
                    expanded=(mid in self.expanded_audits),
                    on_toggle=self.toggle_audit_drawer,
                )
            )

        if not is_stream:
            action_controls: list[ft.Control] = [
                ft.IconButton(
                    icon=ft.Icons.CONTENT_COPY_ROUNDED,
                    icon_size=15,
                    icon_color=pal.text_muted,
                    tooltip="Copy reply",
                    on_click=lambda _, txt=content: self.copy_to_clipboard(txt),
                ),
                ft.IconButton(
                    icon=ft.Icons.REFRESH_ROUNDED,
                    icon_size=16,
                    icon_color=pal.text_muted,
                    tooltip="Regenerate branch",
                    on_click=lambda _, target=mid: self.regenerate_assistant_turn(target),
                ),
                ft.IconButton(
                    icon=ft.Icons.IOS_SHARE_ROUNDED,
                    icon_size=15,
                    icon_color=pal.text_muted,
                    tooltip="Share PII-redacted card",
                    on_click=lambda _, target=mid: self.share_redacted_turn(target),
                ),
                ft.IconButton(
                    icon=ft.Icons.FLAG_OUTLINED,
                    icon_size=15,
                    icon_color=pal.text_muted,
                    tooltip="Report inaccurate or offensive AI output",
                    on_click=lambda _, target=mid: self.report_ai_message(target),
                ),
            ]
            if branch_nav is not None:
                action_controls.append(branch_nav)
            if msg.get("route"):
                lat = f" · {int(msg['latency_ms'])}ms" if msg.get("latency_ms") is not None else ""
                action_controls.append(
                    ft.Text(
                        f"{msg.get('provider') or msg['route']}{lat}",
                        size=10.5,
                        color=pal.text_muted,
                        font_family="monospace",
                    )
                )
            stack_items.append(
                ft.Row(
                    spacing=2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=action_controls,
                )
            )

        if self.expanded_action_menu_msg_id == mid:
            stack_items.append(
                ft.Container(
                    padding=8,
                    border_radius=10,
                    bgcolor=pal.elevated,
                    border=ft.Border.all(1, pal.border_strong),
                    content=ft.Row(
                        spacing=8,
                        wrap=True,
                        controls=[
                            ft.OutlinedButton(content="Copy Markdown", on_click=lambda _, t=content: self.copy_to_clipboard(t)),
                            ft.OutlinedButton(content="Regenerate", on_click=lambda _, target=mid: self.regenerate_assistant_turn(target)),
                            ft.OutlinedButton(content="Share Redacted", on_click=lambda _, target=mid: self.share_redacted_turn(target)),
                            ft.OutlinedButton(content="Report AI Output", on_click=lambda _, target=mid: self.report_ai_message(target)),
                        ],
                    ),
                )
            )

        # Wrap assistant reply in GestureDetector for mobile long-press & swipe quick-actions
        return ft.GestureDetector(
            on_long_press=lambda _, target=mid: self.toggle_message_action_sheet(target),
            on_pan_end=lambda _, target=mid: self.toggle_message_action_sheet(target),
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=4),
                content=ft.Column(spacing=8, tight=True, controls=stack_items),
            ),
        )

    def build_chat_feed_view(self, pal: ThemePalette) -> ft.ListView:
        messages = (
            get_active_branch_messages(self.active_chat_id, db_path=self.db_path)
            if self.active_chat_id
            else []
        )

        feed_items: list[ft.Control] = []
        if not self.onboarding_completed:
            feed_items.append(build_onboarding_card(self, pal))

        if not messages:
            starter_cards = [
                ft.Container(
                    padding=14,
                    border_radius=12,
                    bgcolor=pal.surface,
                    border=ft.Border.all(1, pal.border),
                    on_click=lambda _, item=sp: self.use_starter_prompt(item),
                    content=ft.Column(
                        spacing=4,
                        tight=True,
                        controls=[
                            ft.Text(sp["tag"], size=10, weight=ft.FontWeight.W_700, color=pal.accent, font_family="monospace"),
                            ft.Text(sp["title"], size=13.5, weight=ft.FontWeight.W_600, color=pal.text_primary),
                            ft.Text(sp["prompt"], size=12, color=pal.text_secondary, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                        ],
                    ),
                )
                for sp in STARTER_PROMPTS
            ]
            feed_items.append(
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=24),
                    content=ft.Column(
                        spacing=14,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.BALANCE_ROUNDED, size=34, color=pal.accent),
                            ft.Text(
                                "Think clearly. Zero flattery.",
                                size=22,
                                weight=ft.FontWeight.W_700,
                                color=pal.text_primary,
                                text_align=ft.TextAlign.CENTER,
                            ),
                            ft.Text(
                                "Ask anything in Standard mode, or switch to Adversary to stress-test assumptions and catch contradictions.",
                                size=13,
                                color=pal.text_secondary,
                                text_align=ft.TextAlign.CENTER,
                            ),
                            ft.Column(spacing=10, controls=starter_cards),
                        ],
                    ),
                )
            )
        else:
            feed_items.extend(self._build_message_tile(m, pal) for m in messages)

        return ft.ListView(
            expand=True,
            auto_scroll=bool(messages),
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=18, vertical=14),
            controls=feed_items,
        )

    def _build_composer_bar(self, pal: ThemePalette) -> ft.Container:
        self.composer_input.color = pal.text_primary

        banners: list[ft.Control] = []
        if self.toast_banner_text:
            banners.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=5),
                    border_radius=8,
                    bgcolor=pal.elevated,
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(self.toast_banner_text, size=11.5, color=pal.accent, expand=True),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED,
                                icon_size=14,
                                on_click=lambda _: self.show_toast(""),
                            ),
                        ],
                    ),
                )
            )
        if self.editing_branch_banner_text:
            banners.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=5),
                    border_radius=8,
                    bgcolor=pal.accent_soft,
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(self.editing_branch_banner_text, size=11.5, color=pal.accent),
                            ft.TextButton(content="Cancel", on_click=lambda _: self.cancel_edit_branch()),
                        ],
                    ),
                )
            )
        if self.staged_attachments:
            chips = [
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                    border_radius=8,
                    bgcolor=pal.elevated,
                    border=ft.Border.all(1, pal.border_strong),
                    content=ft.Row(
                        spacing=4,
                        tight=True,
                        controls=[
                            ft.Text(a.file_name, size=11.5, color=pal.text_primary),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED,
                                icon_size=13,
                                on_click=lambda _, digest=a.sha256: self.remove_staged_attachment(digest),
                            ),
                        ],
                    ),
                )
                for a in self.staged_attachments
            ]
            banners.append(ft.Row(spacing=6, wrap=True, controls=chips))

        right_buttons: list[ft.Control] = [
            ft.IconButton(
                icon=ft.Icons.MIC_ROUNDED if self.dictation_active else ft.Icons.MIC_NONE_ROUNDED,
                icon_size=20,
                icon_color=pal.adversary if self.dictation_active else pal.text_secondary,
                tooltip="Voice-to-text dictation",
                on_click=lambda _: self.toggle_voice_dictation(),
            ),
        ]
        if self.live_ptt_enabled:
            right_buttons.append(
                ft.IconButton(
                    icon=ft.Icons.GRAPHIC_EQ_ROUNDED,
                    icon_size=19,
                    icon_color=pal.emerald if self.live_ptt_recording else pal.text_secondary,
                    tooltip="Push-to-talk live voice",
                    on_click=lambda _: self.toggle_live_ptt_session(),
                )
            )
        right_buttons.append(
            ft.IconButton(
                icon=ft.Icons.STOP_CIRCLE_ROUNDED if self.is_streaming else ft.Icons.ARROW_UPWARD_ROUNDED,
                icon_size=22,
                icon_color=pal.adversary if self.is_streaming else "#FFFFFF",
                bgcolor=pal.elevated if self.is_streaming else pal.accent,
                tooltip="Stop generation" if self.is_streaming else "Send message",
                on_click=lambda _: self.trigger_send_from_ui(),
            )
        )

        pill_box = ft.Container(
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            border_radius=24,
            bgcolor=pal.surface,
            border=ft.Border.all(1, pal.border_strong),
            content=ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.END,
                spacing=4,
                controls=[
                    ft.IconButton(
                        icon=ft.Icons.ADD_CIRCLE_OUTLINE_ROUNDED,
                        icon_size=21,
                        icon_color=pal.text_secondary,
                        tooltip="Attach image, PDF, or text file",
                        on_click=lambda _: self.pick_attachments_from_ui(),
                    ),
                    self.composer_input,
                    *right_buttons,
                ],
            ),
        )

        return ft.Container(
            padding=ft.Padding.only(left=14, right=14, top=6, bottom=10),
            bgcolor=pal.bg,
            content=ft.Column(
                spacing=6,
                tight=True,
                controls=[
                    *banners,
                    pill_box,
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[
                            ft.Text(
                                "AI outputs can err · Epistemic reasoning tool, not medical/clinical diagnosis.",
                                size=10.5,
                                color=pal.text_muted,
                            )
                        ],
                    ),
                ],
            ),
        )

    def render(self) -> None:
        """Render responsive SafeArea tree across Mobile (Android) and Desktop (Linux/Web)."""
        pal = self._palette()
        self.page.bgcolor = pal.bg
        self.page.theme_mode = (
            ft.ThemeMode.DARK if pal.is_dark else ft.ThemeMode.LIGHT
        )
        mobile = is_mobile_layout(self.page)

        # Secondary Epistemic Lab surface (NavigationRail on desktop, NavigationBar on mobile)
        if self.epistemic_lab_open:
            lab_view = self.build_active_view()
            if mobile:
                self.page.navigation_bar = self.build_navigation_bar()
                root_body: ft.Control = lab_view
            else:
                self.page.navigation_bar = None
                root_body = ft.Row(
                    expand=True,
                    spacing=0,
                    controls=[
                        self.build_navigation_rail(),
                        ft.VerticalDivider(width=1, color=pal.border),
                        lab_view,
                    ],
                )
            self.page.controls.clear()
            self.page.add(ft.SafeArea(expand=True, content=root_body))
            self._safe_update()
            return

        # Default Conversation-First Surface: zero bottom NavigationBar clutter
        self.page.navigation_bar = None

        if self.active_overlay == "memory":
            main_pane: ft.Control = build_memory_vault_panel(self, pal)
        elif self.active_overlay == "settings":
            main_pane = build_settings_and_billing_panel(self, pal)
        else:
            main_pane = ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self._build_top_bar(pal),
                    self.build_chat_feed_view(pal),
                    self._build_composer_bar(pal),
                ],
            )

        if self.drawer_open and mobile:
            # Mobile slide-over drawer view with tap-to-close backdrop
            body: ft.Control = ft.Row(
                expand=True,
                spacing=0,
                controls=[
                    build_thread_drawer_panel(self, pal, width=290),
                    ft.Container(
                        expand=True,
                        bgcolor="#AA000000",
                        alignment=ft.Alignment.CENTER,
                        on_click=lambda _: self.toggle_drawer(),
                        content=ft.Text("Tap to return to chat", size=12, color="#FFFFFF"),
                    ),
                ],
            )
        elif self.drawer_open and not mobile:
            body = ft.Row(
                expand=True,
                spacing=0,
                controls=[
                    build_thread_drawer_panel(self, pal, width=280),
                    ft.Container(expand=True, content=main_pane),
                ],
            )
        else:
            body = main_pane

        self.page.controls.clear()
        self.page.add(ft.SafeArea(expand=True, content=body))
        self._safe_update()


def build_app(
    page: ft.Page,
    db_path: str | Path = DEFAULT_DB_PATH,
    keystore: SecureKeyStore | None = None,
    router: ProviderRouter | None = None,
) -> DialecticOSApp:
    """Instantiate and mount the Dialectic OS v2 conversational UI on a Flet Page."""
    app = DialecticOSApp(page=page, db_path=db_path, keystore=keystore, router=router)
    app.mount()
    return app


def main(page: ft.Page) -> None:
    """Flet cross-platform entry point."""
    build_app(page)


if __name__ == "__main__":
    assets_path = Path(__file__).resolve().parent / "assets"
    assets = str(assets_path) if assets_path.exists() else "assets"
    if "--web" in sys.argv:
        # Browser mode: avoids the Linux desktop GPU (Impeller/Wayland) blank-window issue.
        ft.run(main, assets_dir=assets, view=ft.AppView.WEB_BROWSER, port=8550, no_cdn=True)
    else:
        ft.run(main, assets_dir=assets)
