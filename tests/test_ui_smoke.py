"""Headless smoke and interaction tests for main.py cross-platform Flet UI and Play Store assets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import flet as ft

from core.db import (
    get_setting,
    list_critiques,
    list_daily_logs,
    list_roadmap_nodes,
    list_trait_habits,
    resolve_default_db_path,
)
from main import SAMPLE_CLAIM_PRESETS, DialecticOSApp, build_app, is_mobile_layout


class _DummyPage:
    """Lightweight headless Flet Page double for verifying control-tree construction and state mutations."""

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
        self.controls: list[ft.Control] = []
        self.update_calls = 0

    def add(self, *controls: ft.Control) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.update_calls += 1


def test_desktop_navigation_rail_vs_android_navigation_bar(tmp_path: Path, monkeypatch: Any) -> None:
    db_file = tmp_path / "ui_layout.db"

    # Verify Android FLET_APP_STORAGE_DATA writable DB path resolution
    android_data_dir = tmp_path / "android_app_data"
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(android_data_dir))
    assert resolve_default_db_path() == android_data_dir / "dialectic_os.db"
    monkeypatch.delenv("FLET_APP_STORAGE_DATA", raising=False)

    linux_page: Any = _DummyPage(platform=ft.PagePlatform.LINUX, width=1280.0)
    assert is_mobile_layout(linux_page) is False
    app = build_app(linux_page, db_path=db_file)
    assert linux_page.navigation_bar is None
    assert isinstance(app.build_navigation_rail(), ft.NavigationRail)

    # Switch to Android mobile layout and verify NavigationBar activates.
    linux_page.platform = ft.PagePlatform.ANDROID
    linux_page.width = 412.0
    assert is_mobile_layout(linux_page) is True
    app.render()
    assert isinstance(linux_page.navigation_bar, ft.NavigationBar)


def test_all_four_views_presets_and_in_app_ollama_host_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "ui_actions.db"
    page: Any = _DummyPage(platform=ft.PagePlatform.LINUX, width=1200.0)
    app: DialecticOSApp = build_app(page, db_path=db_file)

    # Verify all 4 views build cleanly as full-width ListView containers without exceptions.
    for view_idx in range(4):
        app.select_view(view_idx)
        built = app.build_active_view()
        assert isinstance(built, ft.ListView)

    # Verify Quick-Start Operator Guide toggle.
    app._toggle_guide()
    assert app.guide_expanded is True
    app._toggle_guide()
    assert app.guide_expanded is False

    # Test in-app OLLAMA_HOST setting persistence for Android-to-Linux Tailscale use.
    app._toggle_settings()
    assert app.settings_expanded is True
    app.host_input.value = "100.64.42.9:11434"
    app.model_input.value = "qwen2.5:7b"
    app.save_ollama_settings()
    assert get_setting("OLLAMA_HOST", db_path=db_file) == "http://100.64.42.9:11434"
    assert get_setting("OLLAMA_MODEL", db_path=db_file) == "qwen2.5:7b"

    # Test 1-click preset loader + offline critique execution through the UI controller.
    app.select_view(0)
    app.load_preset_claim(SAMPLE_CLAIM_PRESETS[0], auto_run=False)
    assert "holdout test set" in (app.claim_input.value or "")
    outcome = app.execute_critique(force_offline=True)
    assert outcome is not None
    assert outcome.is_offline_fallback is True
    assert len(list_critiques(db_path=db_file)) == 5  # 4 seeded + 1 newly executed

    app.clear_claim_input()
    assert app.claim_input.value == ""

    # Update daily stats through View 1.
    app.select_view(1)
    app.log_energy_dropdown.value = "low"
    app.log_focus_input.value = "108"
    app.log_sleep_input.value = "5.5"
    app.save_daily_telemetry()
    latest_log = list_daily_logs(db_path=db_file)[-1]
    assert latest_log["energy_level"] == "low"

    # Toggle a habit and add a new protocol in View 2.
    app.select_view(2)
    habits = list_trait_habits(db_path=db_file)
    app.handle_habit_toggle(habits[0]["id"], not bool(habits[0]["completed_today"]))
    app.new_habit_title.value = "Zero-Flattery Code Self-Review"
    app.new_habit_protocol.value = "List two failure modes on every PR description before requesting review."
    app.new_habit_cue.value = "Did I document how this patch breaks under load?"
    app.handle_add_habit()
    assert len(list_trait_habits(db_path=db_file)) == 7

    # Filter and advance a roadmap node in View 3.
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
