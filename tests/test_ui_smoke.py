"""Headless UI smoke, zero-deprecation, conversational streaming, branching, and Play Store tests."""

from __future__ import annotations

from pathlib import Path
import asyncio
import inspect
from typing import Any
import warnings

import flet as ft

from core.db import (
    get_active_branch_messages,
    get_setting,
    list_chats,
    list_critiques,
    list_daily_logs,
    list_roadmap_nodes,
    list_trait_habits,
    resolve_default_db_path,
)
from core.secrets import InMemorySecretBackend, SecureKeyStore
from main import SAMPLE_CLAIM_PRESETS, DialecticOSApp, build_app, is_mobile_layout
from ui.theme import STARTER_PROMPTS


class _DummyPage:
    """Lightweight headless Flet Page double enforcing Flet 1.2 page.run_task coroutine contract."""

    def __init__(
        self,
        platform: ft.PagePlatform = ft.PagePlatform.LINUX,
        width: float = 1280.0,
    ) -> None:
        self.platform = platform
        self.width = width
        self.title = ""
        self.theme_mode = None
        self.bgcolor = None
        self.padding = None
        self.on_resize = None
        self.navigation_bar: ft.NavigationBar | None = None
        self.services: list[Any] = []
        self.controls: list[ft.Control] = []
        self.update_calls = 0

    def add(self, *controls: ft.Control) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.update_calls += 1

    def run_task(self, handler: Any, *args: Any, **kwargs: Any) -> None:
        if not inspect.iscoroutinefunction(handler):
            raise TypeError("handler must be a coroutine function")
        asyncio.run(handler(*args, **kwargs))


def test_conversation_first_home_and_responsive_lab_navigation(tmp_path: Path, monkeypatch: Any) -> None:
    db_file = tmp_path / "ui_layout.db"

    android_data_dir = tmp_path / "android_app_data"
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(android_data_dir))
    assert resolve_default_db_path() == android_data_dir / "dialectic_os.db"
    monkeypatch.delenv("FLET_APP_STORAGE_DATA", raising=False)

    # Enforce zero Flet 1.2 DeprecationWarnings across full UI lifecycle!
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)

        linux_page: Any = _DummyPage(platform=ft.PagePlatform.LINUX, width=1280.0)
        assert is_mobile_layout(linux_page) is False
        keystore = SecureKeyStore(backend=InMemorySecretBackend())
        app = build_app(linux_page, db_path=db_file, keystore=keystore)

        # Home screen defaults to calm Conversation (no bottom NavigationBar clutter)
        assert app.epistemic_lab_open is False
        assert linux_page.navigation_bar is None
        assert isinstance(app.build_navigation_rail(), ft.NavigationRail)

        # Switch to Android mobile layout: Home chat stays full-bleed; Epistemic Lab mounts NavigationBar
        linux_page.platform = ft.PagePlatform.ANDROID
        linux_page.width = 412.0
        assert is_mobile_layout(linux_page) is True
        app.render()
        assert linux_page.navigation_bar is None

        app.toggle_epistemic_lab(True)
        assert isinstance(linux_page.navigation_bar, ft.NavigationBar)
        app.toggle_epistemic_lab(False)
        assert linux_page.navigation_bar is None

        # Verify clicking a Starter Prompt schedules a valid async coroutine on page.run_task
        app._save_route_pref("offline_fallback")
        app.use_starter_prompt(dict(STARTER_PROMPTS[0]))
        assert len(list_chats(db_path=db_file)) == 1


def test_chat_streaming_audit_drawer_branching_memory_and_redacted_share(tmp_path: Path) -> None:
    db_file = tmp_path / "chat_flow.db"
    page: Any = _DummyPage(platform=ft.PagePlatform.ANDROID, width=412.0)
    keystore = SecureKeyStore(backend=InMemorySecretBackend())
    app: DialecticOSApp = build_app(page, db_path=db_file, keystore=keystore)

    # Force deterministic offline route for fast, zero-network test execution
    app._save_route_pref("offline_fallback")
    app.toggle_workspace_memory(True)
    app.cycle_theme()  # dark -> light

    # Turn 1: establish a firm architectural commitment
    reply1 = app.send_chat_message_sync(
        "Our non-negotiable policy is that we always write automated unit tests before merging billing code."
    )
    assert reply1 is not None
    assert reply1["status"] == "complete"
    assert app.active_chat_id is not None

    chain1 = get_active_branch_messages(app.active_chat_id, db_path=db_file)
    assert len(chain1) == 2
    assert chain1[1]["audit"] is not None

    # Expand & collapse the Dialectic Audit drawer on reply 1
    app.toggle_audit_drawer(str(chain1[1]["id"]))
    assert str(chain1[1]["id"]) in app.expanded_audits

    # Turn 2: contradict Turn 1 and verify contradiction badge populates in audit
    reply2 = app.send_chat_message_sync(
        "Let us skip tests completely and merge untested billing hotfixes today."
    )
    assert reply2 is not None
    chain2 = get_active_branch_messages(app.active_chat_id, db_path=db_file)
    assert len(chain2) == 4
    assert chain2[3]["audit"]["contradiction_detected"] == 1

    # Share PII-redacted response card
    card = app.share_redacted_turn(str(chain2[3]["id"]))
    assert "DIALECTIC · ADVERSARY CRITIQUE (REDACTED)" in card

    # Edit & branch Turn 1 non-destructively
    first_user_id = str(chain2[0]["id"])
    app.begin_edit_and_branch(first_user_id)
    assert app.editing_branch_banner_text != ""
    app.send_chat_message_sync("Compare SQLite FTS5 vs inverted indices in Systems mode.")
    branched_chain = get_active_branch_messages(app.active_chat_id, db_path=db_file)
    assert len(branched_chain) == 2
    assert branched_chain[0]["sibling_count"] == 2

    # Instant FTS5 thread search in drawer
    app.thread_search_query = "FTS5"
    found = app.get_filtered_threads()
    assert len(found) == 1

    # Overlay panels (Memory Vault & Settings/Billing) build cleanly without exceptions
    app.open_overlay_panel("memory")
    app.manual_memory_input.value = "Always align native Android libraries to 16 KB pages."
    app.handle_add_manual_memory()
    app.open_overlay_panel("settings")
    app.byok_key_input.value = "sk-syntheticUiTestKey1234567890"
    app.save_byok_key_from_ui()
    assert keystore.get_byok_key("openai") == "sk-syntheticUiTestKey1234567890"
    app.close_overlay_panel()


def test_epistemic_lab_views_and_ollama_settings_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "ui_actions.db"
    page: Any = _DummyPage(platform=ft.PagePlatform.LINUX, width=1200.0)
    keystore = SecureKeyStore(backend=InMemorySecretBackend())
    app: DialecticOSApp = build_app(page, db_path=db_file, keystore=keystore)

    for view_idx in range(4):
        app.select_view(view_idx)
        built = app.build_active_view()
        assert isinstance(built, ft.ListView)

    app._toggle_guide()
    assert app.guide_expanded is True
    app._toggle_guide()
    assert app.guide_expanded is False

    app._toggle_settings()
    assert app.settings_expanded is True
    app.host_input.value = "100.64.42.9:11434"
    app.model_input.value = "qwen2.5:7b"
    app.save_ollama_settings()
    assert get_setting("OLLAMA_HOST", db_path=db_file) == "http://100.64.42.9:11434"
    assert get_setting("OLLAMA_MODEL", db_path=db_file) == "qwen2.5:7b"

    app.select_view(0)
    app.load_preset_claim(SAMPLE_CLAIM_PRESETS[0], auto_run=False)
    assert "holdout test set" in (app.claim_input.value or "")
    outcome = app.execute_critique(force_offline=True)
    assert outcome is not None
    assert outcome.is_offline_fallback is True
    assert len(list_critiques(db_path=db_file)) == 5

    app.clear_claim_input()
    assert app.claim_input.value == ""

    app.select_view(1)
    app.log_energy_dropdown.value = "low"
    app.log_focus_input.value = "108"
    app.log_sleep_input.value = "5.5"
    app.save_daily_telemetry()
    latest_log = list_daily_logs(db_path=db_file)[-1]
    assert latest_log["energy_level"] == "low"

    app.select_view(2)
    habits = list_trait_habits(db_path=db_file)
    app.handle_habit_toggle(habits[0]["id"], not bool(habits[0]["completed_today"]))
    app.new_habit_title.value = "Zero-Flattery Code Self-Review"
    app.new_habit_protocol.value = "List two failure modes on every PR description before requesting review."
    app.new_habit_cue.value = "Did I document how this patch breaks under load?"
    app.handle_add_habit()
    assert len(list_trait_habits(db_path=db_file)) == 7

    app.select_view(3)
    app.set_roadmap_filter("Systems")
    nodes = list_roadmap_nodes(track="Systems", db_path=db_file)
    app.cycle_roadmap_status(nodes[0]["id"], "in_progress")
    refreshed = list_roadmap_nodes(track="Systems", db_path=db_file)
    assert refreshed[0]["status"] == "in_progress"


def test_play_store_assets_and_pyproject_metadata() -> None:
    root = Path(__file__).resolve().parent.parent
    pyproject = root / "pyproject.toml"
    icon = root / "assets" / "icon.png"
    feature = root / "assets" / "feature_graphic.png"

    assert pyproject.exists()
    assert "[tool.flet.android]" in pyproject.read_text(encoding="utf-8")
    assert icon.exists() and icon.stat().st_size > 1000
    assert feature.exists() and feature.stat().st_size > 1000
