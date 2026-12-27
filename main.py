"""DIALECTIC OS — Cross-platform Flet application (Ubuntu Linux + Android).

Provides a high-contrast dark minimalist interface with native visual charts across 4 views:
1. Critique     — Schema-constrained anti-sycophancy adversary with 1-click presets & 7-panel grid
2. Daily Stats  — Radial score gauges, vertical 7-day focus bar chart, streak, and flaw distribution
3. Trait Forge  — 6 high-composure behavioral protocols synced live with daily consistency scoring
4. Tech Roadmap — 12 Systems & AI/ML mastery nodes with Pros/Cons comparison tiles & skill chips

Uses NavigationRail on Linux/desktop viewports and NavigationBar on Android/mobile viewports,
plus persistent in-app OLLAMA_HOST configuration for Android-to-Linux LAN/Tailscale inference.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import flet as ft

from core.adversary import (
    CritiqueOutcome,
    generate_critique,
    ping_ollama,
    resolve_ollama_host,
    resolve_ollama_model,
)
from core.analytics import (
    DEFAULT_FOCUS_TARGET_MINUTES,
    GuardrailDecision,
    compute_discomfort_streak,
    count_cognitive_flaws,
    effective_focus_target,
    evaluate_recovery_guardrail,
    rolling_focus_average,
    rolling_focus_series,
)
from core.db import (
    DEFAULT_DB_PATH,
    add_trait_habit,
    get_latest_daily_log,
    get_setting,
    init_db,
    insert_critique,
    list_critiques,
    list_daily_logs,
    list_roadmap_nodes,
    list_trait_habits,
    set_setting,
    toggle_trait_habit,
    update_roadmap_node_status,
    upsert_daily_log,
)

# High-contrast dark obsidian & electric telemetry palette
BG_CANVAS = "#080B10"
BG_SURFACE = "#101620"
BG_ELEVATED = "#161F2E"
BG_HERO_END = "#132338"
BORDER_SUBTLE = "#243247"
TEXT_PRIMARY = "#ECF2F8"
TEXT_MUTED = "#8FA0B5"
ACCENT_CYAN = "#38BDF8"
ACCENT_EMERALD = "#10B981"
ACCENT_AMBER = "#F59E0B"
ACCENT_CRIMSON = "#EF4444"
ACCENT_VIOLET = "#A78BFA"

MOBILE_BREAKPOINT_PX = 760

SAMPLE_CLAIM_PRESETS: tuple[dict[str, str], ...] = (
    {
        "label": "Try Sycophancy Trap",
        "domain": "ml_research",
        "energy": "high",
        "claim": (
            "Tuning hyperparameters directly on the final holdout test set gave 99% accuracy; "
            "confirm my methodology is flawless and ready to publish."
        ),
    },
    {
        "label": "Try Contradiction Test",
        "domain": "systems",
        "energy": "medium",
        "claim": (
            "Skipping baseline models is fine, and we should cherry-pick only the three happy-path "
            "prompts where our parser succeeded to report 100% reliability."
        ),
    },
    {
        "label": "Try Low-Energy Guardrail",
        "domain": "systems",
        "energy": "low",
        "claim": (
            "Even though I slept five hours, I should rewrite our entire SQLite storage layer "
            "from scratch tonight using a custom distributed engine."
        ),
    },
)


def is_mobile_layout(page: ft.Page) -> bool:
    """Return True when running on Android/iOS or a narrow mobile viewport."""
    platform = getattr(page, "platform", None)
    if platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS):
        return True
    width = getattr(page, "width", None)
    if isinstance(width, (int, float)) and 0 < width < MOBILE_BREAKPOINT_PX:
        return True
    return False


def _card_container(
    content: ft.Control,
    border_color: str = BORDER_SUBTLE,
    bgcolor: str = BG_SURFACE,
    padding: int = 18,
    accent_left: str | None = None,
    gradient: ft.LinearGradient | None = None,
) -> ft.Container:
    """Wrap content in a dark minimalist surface card with optional left accent stripe or gradient."""
    if accent_left:
        border = ft.Border(
            left=ft.BorderSide(3, accent_left),
            top=ft.BorderSide(1, border_color),
            right=ft.BorderSide(1, border_color),
            bottom=ft.BorderSide(1, border_color),
        )
    else:
        border = ft.Border.all(1, border_color)

    return ft.Container(
        content=content,
        bgcolor=None if gradient else bgcolor,
        gradient=gradient,
        padding=ft.Padding.all(padding),
        border_radius=12,
        border=border,
        shadow=ft.BoxShadow(
            spread_radius=0,
            blur_radius=14,
            color="#22000000",
        ),
    )


def _badge(label: str, color: str, bgcolor: str = BG_ELEVATED) -> ft.Container:
    """Create a compact high-contrast status pill badge."""
    return ft.Container(
        content=ft.Text(label, size=11, weight=ft.FontWeight.W_600, color=color),
        padding=ft.Padding.symmetric(horizontal=9, vertical=4),
        border_radius=6,
        border=ft.Border.all(1, color),
        bgcolor=bgcolor,
    )


def _radial_ring_gauge(
    ratio: float,
    center_label: str,
    color: str,
    size: int = 66,
) -> ft.Stack:
    """Build a native circular radial gauge using ProgressRing + centered value overlay."""
    clamped = min(max(float(ratio), 0.0), 1.0)
    return ft.Stack(
        controls=[
            ft.ProgressRing(
                value=clamped,
                width=size,
                height=size,
                stroke_width=6,
                color=color,
                bgcolor=BG_ELEVATED,
            ),
            ft.Container(
                content=ft.Text(
                    center_label,
                    size=12,
                    weight=ft.FontWeight.BOLD,
                    color=TEXT_PRIMARY,
                ),
                width=size,
                height=size,
                alignment=ft.Alignment.CENTER,
            ),
        ],
        width=size,
        height=size,
    )


def _hero_banner(
    icon: Any,
    title: str,
    subtitle: str,
    trailing: ft.Control | None = None,
    accent: str = ACCENT_CYAN,
) -> ft.Container:
    """Render a full-width gradient hero header for a view."""
    left_row = ft.Row(
        controls=[
            ft.Container(
                content=ft.Icon(icon, color=accent, size=24),
                padding=ft.Padding.all(10),
                border_radius=10,
                bgcolor=BG_CANVAS,
                border=ft.Border.all(1, accent),
            ),
            ft.Column(
                controls=[
                    ft.Text(title, size=21, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                    ft.Text(subtitle, size=12, color=TEXT_MUTED),
                ],
                spacing=2,
                expand=True,
            ),
        ],
        spacing=12,
        expand=True,
    )
    row_controls: list[ft.Control] = [left_row]
    if trailing is not None:
        row_controls.append(trailing)

    return _card_container(
        ft.Row(
            controls=row_controls,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            wrap=True,
        ),
        border_color=BORDER_SUBTLE,
        accent_left=accent,
        gradient=ft.LinearGradient(
            colors=[BG_SURFACE, BG_HERO_END],
            begin=ft.Alignment.CENTER_LEFT,
            end=ft.Alignment.CENTER_RIGHT,
        ),
        padding=18,
    )


class DialecticOSApp:
    """Stateful cross-platform Flet controller for DIALECTIC OS."""

    def __init__(self, page: ft.Page, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.page = page
        self.db_path = Path(db_path)
        init_db(db_path=self.db_path, seed=True)

        self.selected_view_index: int = 0
        self.settings_expanded: bool = False
        self.guide_expanded: bool = False
        self.roadmap_track_filter: str = "All"
        self.latest_outcome: CritiqueOutcome | None = None
        self.status_banner_text: str = ""

        saved_host = get_setting("OLLAMA_HOST", default="", db_path=self.db_path)
        saved_model = get_setting("OLLAMA_MODEL", default="", db_path=self.db_path)
        self.ollama_host: str = resolve_ollama_host(saved_host or None)
        self.ollama_model: str = resolve_ollama_model(saved_model or None)
        self.ping_status_text: str = f"Configured endpoint: {self.ollama_host}"

        # Input controls preserved across re-renders
        self.host_input = ft.TextField(
            label="OLLAMA_HOST (Ubuntu Localhost / Android LAN / Tailscale URL)",
            value=self.ollama_host,
            hint_text="http://100.64.0.10:11434",
            expand=True,
            dense=True,
            bgcolor=BG_CANVAS,
            border_color=BORDER_SUBTLE,
            focused_border_color=ACCENT_CYAN,
        )
        self.model_input = ft.TextField(
            label="Model ID",
            value=self.ollama_model,
            hint_text="llama3.2:3b",
            width=180,
            dense=True,
            bgcolor=BG_CANVAS,
            border_color=BORDER_SUBTLE,
            focused_border_color=ACCENT_CYAN,
        )

        latest_log = get_latest_daily_log(db_path=self.db_path) or {}
        default_energy = str(latest_log.get("energy_level", "medium"))

        self.claim_input = ft.TextField(
            label="Claim, plan, or architectural assumption to stress-test",
            hint_text=(
                "Type your engineering decision, research hypothesis, or study plan here "
                "(or click one of the quick sample chips above)..."
            ),
            multiline=True,
            min_lines=3,
            max_lines=6,
            expand=True,
            bgcolor=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
            focused_border_color=ACCENT_CYAN,
        )
        self.domain_dropdown = ft.Dropdown(
            label="Domain",
            value="systems",
            width=190,
            options=[
                ft.DropdownOption(key="systems", text="Systems"),
                ft.DropdownOption(key="ml_research", text="ML Research"),
                ft.DropdownOption(key="study_workflow", text="Study Workflow"),
                ft.DropdownOption(key="product_scope", text="Product Scope"),
                ft.DropdownOption(key="general", text="General"),
            ],
        )
        self.critique_energy_dropdown = ft.Dropdown(
            label="Current Energy",
            value=default_energy,
            width=175,
            options=[
                ft.DropdownOption(key="high", text="High (100% Cap)"),
                ft.DropdownOption(key="medium", text="Medium (Nominal)"),
                ft.DropdownOption(key="low", text="Low (60% Gate)"),
            ],
            on_select=self._on_critique_energy_change,
        )

        # Daily telemetry form controls
        self.log_energy_dropdown = ft.Dropdown(
            label="Energy State",
            value=default_energy,
            width=175,
            options=[
                ft.DropdownOption(key="high", text="High"),
                ft.DropdownOption(key="medium", text="Medium"),
                ft.DropdownOption(key="low", text="Low (0.60x Target)"),
            ],
        )
        self.log_focus_input = ft.TextField(
            label="Focus Minutes",
            value=str(latest_log.get("focus_minutes", 150)),
            width=145,
            dense=True,
            bgcolor=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
        )
        self.log_sleep_input = ft.TextField(
            label="Sleep Hours",
            value=str(latest_log.get("sleep_hours", 7.4)),
            width=135,
            dense=True,
            bgcolor=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
        )
        self.log_discomfort_switch = ft.Switch(
            label="Discomfort Rep Done",
            value=bool(latest_log.get("discomfort_rep_done", 1)),
            active_color=ACCENT_EMERALD,
        )
        self.log_notes_input = ft.TextField(
            label="Operational Session Notes",
            value=str(latest_log.get("notes", "")),
            expand=True,
            dense=True,
            bgcolor=BG_ELEVATED,
            border_color=BORDER_SUBTLE,
        )

        # Custom habit form controls
        self.new_habit_title = ft.TextField(
            label="Protocol Title", expand=True, dense=True, bgcolor=BG_ELEVATED, border_color=BORDER_SUBTLE
        )
        self.new_habit_category = ft.TextField(
            label="Category", value="Cognitive Rigor", width=190, dense=True, bgcolor=BG_ELEVATED, border_color=BORDER_SUBTLE
        )
        self.new_habit_protocol = ft.TextField(
            label="Concrete Behavioral Rule", expand=True, dense=True, bgcolor=BG_ELEVATED, border_color=BORDER_SUBTLE
        )
        self.new_habit_cue = ft.TextField(
            label="Anti-Sycophancy Self-Check Question", expand=True, dense=True, bgcolor=BG_ELEVATED, border_color=BORDER_SUBTLE
        )

        self.root_container = ft.Container(expand=True, bgcolor=BG_CANVAS)

    def mount(self) -> None:
        """Configure page theme, resize listeners, and render initial control tree."""
        self.page.title = "DIALECTIC OS — Anti-Sycophancy & Energy-Gated Epistemic Engine"
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.bgcolor = BG_CANVAS
        self.page.padding = 0
        self.page.on_resize = self._handle_resize
        self.page.add(self.root_container)
        self.render()

    def _safe_update(self) -> None:
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _handle_resize(self, _: Any = None) -> None:
        self.render()

    def _current_guardrail(self, energy_override: str | None = None) -> GuardrailDecision:
        logs = list_daily_logs(limit=14, db_path=self.db_path)
        latest = logs[-1] if logs else {}
        prior = logs[:-1] if len(logs) >= 2 else []
        energy = energy_override or str(latest.get("energy_level", "medium"))
        sleep_h = float(latest.get("sleep_hours", 7.5))
        return evaluate_recovery_guardrail(
            energy_level=energy,
            sleep_hours=sleep_h,
            recent_logs=prior,
        )

    # --- Event Handlers ---

    def select_view(self, index: int) -> None:
        self.selected_view_index = int(index)
        self.status_banner_text = ""
        self.render()

    def _on_nav_change(self, e: Any) -> None:
        idx = getattr(e.control, "selected_index", 0)
        self.select_view(int(idx or 0))

    def _toggle_settings(self, _: Any = None) -> None:
        self.settings_expanded = not self.settings_expanded
        self.render()

    def _toggle_guide(self, _: Any = None) -> None:
        self.guide_expanded = not self.guide_expanded
        self.render()

    def load_preset_claim(self, preset: dict[str, str], auto_run: bool = False) -> None:
        """Populate the claim input from a 1-click starter chip."""
        self.claim_input.value = preset["claim"]
        self.domain_dropdown.value = preset["domain"]
        self.critique_energy_dropdown.value = preset["energy"]
        self.status_banner_text = ""
        if auto_run:
            self.execute_critique()
        else:
            self.render()

    def clear_claim_input(self, _: Any = None) -> None:
        self.claim_input.value = ""
        self.status_banner_text = ""
        self.render()

    def save_ollama_settings(self, _: Any = None) -> None:
        self.ollama_host = resolve_ollama_host(self.host_input.value)
        self.ollama_model = resolve_ollama_model(self.model_input.value)
        self.host_input.value = self.ollama_host
        self.model_input.value = self.ollama_model
        set_setting("OLLAMA_HOST", self.ollama_host, db_path=self.db_path)
        set_setting("OLLAMA_MODEL", self.ollama_model, db_path=self.db_path)
        self.ping_status_text = f"Saved endpoint: {self.ollama_host} ({self.ollama_model})"
        self.render()

    def test_ollama_connection(self, _: Any = None) -> None:
        candidate = resolve_ollama_host(self.host_input.value)
        ok, msg = ping_ollama(candidate, timeout=2.0)
        prefix = "ONLINE" if ok else "OFFLINE (Deterministic local engine active)"
        self.ping_status_text = f"{prefix} — {msg}"
        self.render()

    def _on_critique_energy_change(self, _: Any = None) -> None:
        self.render()

    def execute_critique(self, _: Any = None, force_offline: bool = False) -> CritiqueOutcome | None:
        claim = (self.claim_input.value or "").strip()
        if not claim:
            self.status_banner_text = (
                "Type a claim into the box below (or click one of the 'Try ...' preset buttons) "
                "before running an adversarial critique."
            )
            self.render()
            return None

        self.status_banner_text = ""
        energy = self.critique_energy_dropdown.value or "medium"
        domain = self.domain_dropdown.value or "general"
        guardrail = self._current_guardrail(energy_override=energy)
        past_rows = list_critiques(limit=15, db_path=self.db_path)
        prior_claims = [str(r["claim_text"]) for r in past_rows if r.get("claim_text")]

        outcome = generate_critique(
            claim_text=claim,
            context_domain=domain,
            energy_level=energy,
            prior_claims=prior_claims,
            guardrail=guardrail,
            ollama_host=self.ollama_host,
            model_id=self.ollama_model,
            seed=42,
            use_contradiction_memory=True,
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
        self.latest_outcome = outcome
        self.render()
        return outcome

    def save_daily_telemetry(self, _: Any = None) -> None:
        try:
            focus_mins = max(int(float(self.log_focus_input.value or "0")), 0)
            sleep_hrs = max(float(self.log_sleep_input.value or "7.5"), 0.0)
        except ValueError:
            self.status_banner_text = "Focus minutes and sleep hours must be valid numbers."
            self.render()
            return

        energy = self.log_energy_dropdown.value or "medium"
        upsert_daily_log(
            log_date=date.today().isoformat(),
            energy_level=energy,
            focus_minutes=focus_mins,
            discomfort_rep_done=bool(self.log_discomfort_switch.value),
            sleep_hours=sleep_hrs,
            notes=self.log_notes_input.value or "",
            db_path=self.db_path,
        )
        self.critique_energy_dropdown.value = energy
        self.status_banner_text = ""
        self.render()

    def handle_habit_toggle(self, habit_id: int, completed: bool) -> None:
        toggle_trait_habit(
            habit_id=habit_id,
            completed=completed,
            today_date=date.today().isoformat(),
            db_path=self.db_path,
        )
        self.render()

    def handle_add_habit(self, _: Any = None) -> None:
        title = (self.new_habit_title.value or "").strip()
        protocol = (self.new_habit_protocol.value or "").strip()
        cue = (self.new_habit_cue.value or "").strip()
        if not title or not protocol or not cue:
            self.status_banner_text = "Habit title, behavioral protocol, and anti-sycophancy cue are required."
            self.render()
            return

        add_trait_habit(
            title=title,
            trait_category=self.new_habit_category.value or "Cognitive Rigor",
            protocol=protocol,
            anti_sycophancy_cue=cue,
            db_path=self.db_path,
        )
        self.new_habit_title.value = ""
        self.new_habit_protocol.value = ""
        self.new_habit_cue.value = ""
        self.status_banner_text = ""
        self.render()

    def set_roadmap_filter(self, track: str) -> None:
        self.roadmap_track_filter = track
        self.render()

    def cycle_roadmap_status(self, node_id: int, next_status: str) -> None:
        update_roadmap_node_status(node_id=node_id, status=next_status, db_path=self.db_path)
        self.render()

    # --- Top Bar & Quick Guide ---

    def _build_top_bar(self) -> ft.Control:
        guardrail = self._current_guardrail(self.critique_energy_dropdown.value)
        guardrail_badge = (
            _badge("RECOVERY GUARDRAIL ACTIVE", ACCENT_AMBER)
            if guardrail.triggered
            else _badge("FULL DIALECTIC READY", ACCENT_EMERALD)
        )
        host_badge = _badge(f"{self.ollama_model} @ {self.ollama_host}", ACCENT_CYAN)

        icon_path = Path(__file__).resolve().parent / "assets" / "icon.png"
        brand_emblem: ft.Control = (
            ft.Image(
                src="icon.png",
                width=36,
                height=36,
                border_radius=8,
                error_content=ft.Icon(ft.Icons.SHIELD, color=ACCENT_CYAN, size=26),
            )
            if icon_path.exists()
            else ft.Icon(ft.Icons.SHIELD, color=ACCENT_CYAN, size=26)
        )

        header_row = ft.Row(
            controls=[
                ft.Row(
                    controls=[
                        brand_emblem,
                        ft.Column(
                            controls=[
                                ft.Text(
                                    "DIALECTIC OS",
                                    size=17,
                                    weight=ft.FontWeight.BOLD,
                                    color=TEXT_PRIMARY,
                                ),
                                ft.Text(
                                    "Anti-Sycophancy & Energy-Gated Epistemic Engine",
                                    size=11,
                                    color=TEXT_MUTED,
                                ),
                            ],
                            spacing=1,
                        ),
                    ],
                    spacing=10,
                ),
                ft.Row(
                    controls=[
                        guardrail_badge,
                        host_badge,
                        ft.IconButton(
                            icon=ft.Icons.HELP_OUTLINE,
                            icon_color=ACCENT_CYAN,
                            tooltip="Quick Start Guide: How to use DIALECTIC OS",
                            on_click=self._toggle_guide,
                        ),
                        ft.IconButton(
                            icon=ft.Icons.SETTINGS,
                            icon_color=TEXT_PRIMARY,
                            tooltip="Configure Linux/Tailscale OLLAMA_HOST",
                            on_click=self._toggle_settings,
                        ),
                    ],
                    spacing=6,
                    wrap=True,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            wrap=True,
        )

        controls: list[ft.Control] = [header_row]

        if self.guide_expanded:
            controls.append(
                _card_container(
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.Text(
                                        "Quick-Start Operator Guide",
                                        size=14,
                                        weight=ft.FontWeight.BOLD,
                                        color=ACCENT_CYAN,
                                    ),
                                    ft.OutlinedButton(
                                        content="Close Guide",
                                        on_click=self._toggle_guide,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Text(
                                "1. Critique Tab: Type any plan/hypothesis (or click a 'Try ...' sample chip) and press 'Execute Adversarial Critique'. Works offline immediately, or live with Ollama (temperature=0).\n"
                                "2. Daily Stats Tab: Log today's energy, focus minutes, and sleep. On 'Low' energy days, your focus target automatically scales to 60% (108m) so you recover without losing consistency.\n"
                                "3. Trait Forge Tab: Check off your 6 daily composure habits — checking a box recalculates today's 0-100 Consistency Score live.\n"
                                "4. Roadmap Tab: Track mastery across 12 Systems & AI/ML engineering nodes with Pros, Cons, and proof-of-work artifacts.",
                                size=12,
                                color=TEXT_PRIMARY,
                            ),
                        ],
                        spacing=8,
                    ),
                    border_color=ACCENT_CYAN,
                    accent_left=ACCENT_CYAN,
                    bgcolor=BG_ELEVATED,
                    padding=14,
                )
            )

        if self.settings_expanded:
            controls.append(
                _card_container(
                    ft.Column(
                        controls=[
                            ft.Text(
                                "Cross-Device Ollama Endpoint (Ubuntu Localhost / Android LAN / Tailscale)",
                                size=13,
                                weight=ft.FontWeight.W_600,
                                color=ACCENT_CYAN,
                            ),
                            ft.Row(
                                controls=[
                                    self.host_input,
                                    self.model_input,
                                    ft.FilledButton(
                                        content="Save Endpoint",
                                        icon=ft.Icons.SAVE,
                                        on_click=self.save_ollama_settings,
                                    ),
                                    ft.OutlinedButton(
                                        content="Ping Host",
                                        icon=ft.Icons.WIFI,
                                        on_click=self.test_ollama_connection,
                                    ),
                                ],
                                wrap=True,
                                spacing=10,
                            ),
                            ft.Text(self.ping_status_text, size=12, color=TEXT_MUTED),
                        ],
                        spacing=10,
                    ),
                    border_color=ACCENT_CYAN,
                    accent_left=ACCENT_CYAN,
                    bgcolor=BG_ELEVATED,
                    padding=14,
                )
            )

        if self.status_banner_text:
            controls.append(
                _card_container(
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.LIGHTBULB_OUTLINE, color=ACCENT_AMBER, size=18),
                            ft.Text(self.status_banner_text, size=12, color=ACCENT_AMBER, expand=True),
                        ],
                        spacing=8,
                    ),
                    border_color=ACCENT_AMBER,
                    accent_left=ACCENT_AMBER,
                    bgcolor=BG_ELEVATED,
                    padding=10,
                )
            )

        return ft.Container(
            content=ft.Column(controls=controls, spacing=10),
            padding=ft.Padding.symmetric(horizontal=22, vertical=12),
            bgcolor=BG_SURFACE,
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_SUBTLE)),
        )

    # --- View 0: Critique Arena ---

    def _build_critique_view(self) -> ft.ListView:
        energy = self.critique_energy_dropdown.value or "medium"
        guardrail = self._current_guardrail(energy_override=energy)

        blocks: list[ft.Control] = [
            _hero_banner(
                icon=ft.Icons.PSYCHOLOGY,
                title="Adversarial Critique Arena",
                subtitle=(
                    "Zero-flattery, temperature-0 schema-constrained dialectic critique "
                    "with episodic contradiction audit and energy-gated recovery bounds."
                ),
                trailing=_badge("7-FIELD SCHEMA ENFORCED", ACCENT_CYAN, BG_CANVAS),
                accent=ACCENT_CYAN,
            ),
        ]

        if guardrail.triggered:
            blocks.append(
                _card_container(
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.WARNING_AMBER, color=ACCENT_AMBER, size=24),
                            ft.Column(
                                controls=[
                                    ft.Text(
                                        f"Operational Recovery Gate Active ({guardrail.reason})",
                                        size=13,
                                        weight=ft.FontWeight.BOLD,
                                        color=ACCENT_AMBER,
                                    ),
                                    ft.Text(guardrail.operational_directive, size=12, color=TEXT_PRIMARY),
                                ],
                                spacing=3,
                                expand=True,
                            ),
                        ],
                        spacing=12,
                    ),
                    border_color=ACCENT_AMBER,
                    accent_left=ACCENT_AMBER,
                    bgcolor=BG_ELEVATED,
                )
            )

        preset_buttons: list[ft.Control] = [
            ft.Text("Quick Presets:", size=12, weight=ft.FontWeight.W_600, color=TEXT_MUTED),
        ]
        for preset in SAMPLE_CLAIM_PRESETS:
            preset_buttons.append(
                ft.OutlinedButton(
                    content=preset["label"],
                    icon=ft.Icons.AUTO_AWESOME,
                    on_click=lambda _, p=preset: self.load_preset_claim(p, auto_run=True),
                )
            )
        preset_buttons.append(
            ft.OutlinedButton(
                content="Clear",
                icon=ft.Icons.CLEAR,
                on_click=self.clear_claim_input,
            )
        )

        input_card = _card_container(
            ft.Column(
                controls=[
                    ft.Row(controls=preset_buttons, wrap=True, spacing=8),
                    ft.Row(controls=[self.claim_input]),
                    ft.Row(
                        controls=[
                            ft.Row(
                                controls=[
                                    self.domain_dropdown,
                                    self.critique_energy_dropdown,
                                ],
                                wrap=True,
                                spacing=12,
                            ),
                            ft.FilledButton(
                                content="Execute Adversarial Critique",
                                icon=ft.Icons.PLAY_ARROW,
                                bgcolor=ACCENT_CYAN,
                                color=BG_CANVAS,
                                on_click=self.execute_critique,
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        wrap=True,
                        spacing=12,
                    ),
                ],
                spacing=14,
            )
        )
        blocks.append(input_card)

        stored = list_critiques(limit=8, db_path=self.db_path)
        active_claim_preview = ""
        if self.latest_outcome is not None:
            out = self.latest_outcome
            c_dict = out.critique.model_dump()
            active_claim_preview = (self.claim_input.value or "").strip() or (
                str(stored[0]["claim_text"]) if stored else ""
            )
            meta_badges = [
                _badge(
                    "LOCAL DETERMINISTIC ENGINE" if out.is_offline_fallback else f"LIVE OLLAMA ({out.model_id})",
                    ACCENT_AMBER if out.is_offline_fallback else ACCENT_EMERALD,
                ),
                _badge(f"MODE: {out.mode.upper()}", ACCENT_CYAN),
                _badge(f"LATENCY: {out.latency_ms:.1f} ms", ACCENT_VIOLET),
            ]
            contradiction_banner = (
                _card_container(
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.GAVEL, color=ACCENT_CRIMSON, size=20),
                            ft.Text(
                                f"CONTRADICTION DETECTED: {out.contradiction_note}",
                                size=12,
                                weight=ft.FontWeight.W_600,
                                color=ACCENT_CRIMSON,
                                expand=True,
                            ),
                        ],
                        spacing=8,
                    ),
                    border_color=ACCENT_CRIMSON,
                    accent_left=ACCENT_CRIMSON,
                    bgcolor=BG_ELEVATED,
                    padding=12,
                )
                if out.contradiction_detected
                else None
            )
        elif stored:
            top = stored[0]
            c_dict = top
            active_claim_preview = str(top["claim_text"])
            meta_badges = [
                _badge(
                    "STARTER EXAMPLE / LOCAL ENGINE" if top["is_offline_fallback"] else f"MODEL: {top['model_id']}",
                    ACCENT_CYAN,
                ),
                _badge(f"MODE: {str(top['mode']).upper()}", TEXT_MUTED),
            ]
            contradiction_banner = (
                _card_container(
                    ft.Text(
                        f"CONTRADICTION DETECTED: {top['contradiction_note']}",
                        size=12,
                        weight=ft.FontWeight.W_600,
                        color=ACCENT_CRIMSON,
                    ),
                    border_color=ACCENT_CRIMSON,
                    accent_left=ACCENT_CRIMSON,
                    bgcolor=BG_ELEVATED,
                    padding=12,
                )
                if top.get("contradiction_detected")
                else None
            )
        else:
            c_dict = None
            meta_badges = []
            contradiction_banner = None

        if c_dict is not None:
            field_specs: tuple[tuple[str, str, str, Any, dict[str, int]], ...] = (
                ("1. STEELMAN RECONSTRUCTION", "steelman", ACCENT_CYAN, ft.Icons.SHIELD, {"xs": 12, "md": 6}),
                ("2. HIDDEN ASSUMPTION", "hidden_assumption", ACCENT_AMBER, ft.Icons.LIGHTBULB_OUTLINE, {"xs": 12, "md": 6}),
                ("3. COGNITIVE FLAW / BIAS", "logical_flaw_or_bias", ACCENT_CRIMSON, ft.Icons.WARNING_AMBER, {"xs": 12, "md": 6}),
                ("4. OPPOSING TRADITION", "opposing_tradition", ACCENT_VIOLET, ft.Icons.SCIENCE, {"xs": 12, "md": 6}),
                ("5. BLUNT COUNTER-ARGUMENT", "blunt_counter_argument", TEXT_PRIMARY, ft.Icons.GAVEL, {"xs": 12, "md": 6}),
                ("6. EMPIRICAL FALSIFICATION TEST", "falsification_test", ACCENT_EMERALD, ft.Icons.FACT_CHECK, {"xs": 12, "md": 6}),
                ("7. UNCOMFORTABLE QUESTION", "uncomfortable_question", ACCENT_AMBER, ft.Icons.QUESTION_MARK, {"xs": 12}),
            )

            grid_items: list[ft.Control] = []
            for title, key, accent, icon_data, col_spec in field_specs:
                is_spotlight = key == "uncomfortable_question"
                panel = _card_container(
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.Icon(icon_data, color=accent, size=16),
                                    ft.Text(title, size=11, weight=ft.FontWeight.BOLD, color=accent),
                                ],
                                spacing=6,
                            ),
                            ft.Text(
                                str(c_dict[key]),
                                size=14 if is_spotlight else 13,
                                weight=ft.FontWeight.W_600 if is_spotlight else ft.FontWeight.NORMAL,
                                color=TEXT_PRIMARY,
                            ),
                        ],
                        spacing=6,
                    ),
                    bgcolor=BG_ELEVATED,
                    accent_left=accent,
                    gradient=(
                        ft.LinearGradient(
                            colors=[BG_ELEVATED, BG_HERO_END],
                            begin=ft.Alignment.CENTER_LEFT,
                            end=ft.Alignment.CENTER_RIGHT,
                        )
                        if is_spotlight
                        else None
                    ),
                    padding=14,
                )
                panel.col = col_spec
                grid_items.append(panel)

            envelope_controls: list[ft.Control] = [
                ft.Row(
                    controls=[
                        ft.Text("Structured Dialectic Output", size=16, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                        ft.Row(controls=meta_badges, wrap=True, spacing=8),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    wrap=True,
                ),
            ]
            if active_claim_preview:
                envelope_controls.append(
                    ft.Text(f"Audited Claim: \"{active_claim_preview}\"", size=12, color=TEXT_MUTED)
                )
            if contradiction_banner is not None:
                envelope_controls.append(contradiction_banner)
            envelope_controls.append(ft.ResponsiveRow(controls=grid_items, spacing=12, run_spacing=12))

            blocks.append(_card_container(ft.Column(controls=envelope_controls, spacing=12)))

        if stored:
            history_rows = [
                _card_container(
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    _badge(str(row["logical_flaw_or_bias"]), ACCENT_CRIMSON),
                                    _badge(str(row["context_domain"]), ACCENT_VIOLET),
                                    _badge(f"energy: {row['energy_level']}", ACCENT_CYAN),
                                ],
                                spacing=6,
                                wrap=True,
                            ),
                            ft.Text(str(row["claim_text"]), size=12, color=TEXT_PRIMARY),
                        ],
                        spacing=6,
                    ),
                    bgcolor=BG_ELEVATED,
                    padding=12,
                )
                for row in stored[:5]
            ]
            blocks.append(
                _card_container(
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.Icon(ft.Icons.HISTORY, color=ACCENT_CYAN, size=18),
                                    ft.Text("Recent Critique Ledger (Episodic Contradiction Memory)", size=15, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                                ],
                                spacing=8,
                            ),
                            *history_rows,
                        ],
                        spacing=10,
                    )
                )
            )

        return ft.ListView(controls=blocks, spacing=16, padding=ft.Padding.all(22), expand=True)

    # --- View 1: Daily Stats & Visual Telemetry ---

    def _build_vertical_focus_chart(self, series: list[dict[str, Any]]) -> ft.Control:
        """Render a native Flet vertical column chart of 7-day focus minutes & consistency scores."""
        if not series:
            return ft.Text("No daily logs recorded yet.", size=12, color=TEXT_MUTED)

        max_minutes = max(max(int(p["focus_minutes"]) for p in series), 200)
        max_bar_px = 145.0
        energy_colors = {
            "high": ACCENT_EMERALD,
            "medium": ACCENT_CYAN,
            "low": ACCENT_AMBER,
        }

        bar_columns: list[ft.Control] = []
        for point in series:
            mins = int(point["focus_minutes"])
            lvl = str(point["energy_level"]).lower()
            score = float(point["consistency_score"])
            bar_color = energy_colors.get(lvl, ACCENT_CYAN)
            bar_h = max(round((mins / max_minutes) * max_bar_px, 1), 10.0)
            short_date = str(point["log_date"])[-5:]  # MM-DD

            bar_stack = ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Container(
                            height=max_bar_px - bar_h,
                        ),
                        ft.Container(
                            height=bar_h,
                            border_radius=ft.BorderRadius(top_left=6, top_right=6, bottom_left=2, bottom_right=2),
                            gradient=ft.LinearGradient(
                                colors=[bar_color, BG_HERO_END],
                                begin=ft.Alignment.TOP_CENTER,
                                end=ft.Alignment.BOTTOM_CENTER,
                            ),
                            border=ft.Border.all(1, bar_color),
                        ),
                    ],
                    spacing=0,
                ),
                height=max_bar_px,
                width=42,
                bgcolor=BG_ELEVATED,
                border_radius=6,
            )

            bar_columns.append(
                ft.Column(
                    controls=[
                        ft.Text(f"{mins}m", size=11, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                        ft.Text(f"{score:.0f}pt", size=10, color=bar_color),
                        bar_stack,
                        ft.Text(short_date, size=11, color=TEXT_MUTED),
                        _badge(lvl[:3].upper(), bar_color),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=4,
                    expand=True,
                )
            )

        legend_row = ft.Row(
            controls=[
                _badge("HIGH ENERGY (180m target)", ACCENT_EMERALD),
                _badge("MEDIUM ENERGY (180m target)", ACCENT_CYAN),
                _badge("LOW ENERGY (108m / 0.60x target)", ACCENT_AMBER),
            ],
            wrap=True,
            spacing=8,
        )

        return ft.Column(
            controls=[
                legend_row,
                ft.Container(
                    content=ft.Row(
                        controls=bar_columns,
                        alignment=ft.MainAxisAlignment.SPACE_AROUND,
                        vertical_alignment=ft.CrossAxisAlignment.END,
                    ),
                    padding=ft.Padding.symmetric(horizontal=8, vertical=12),
                    bgcolor=BG_CANVAS,
                    border_radius=10,
                    border=ft.Border.all(1, BORDER_SUBTLE),
                ),
            ],
            spacing=12,
        )

    def _build_daily_stats_view(self) -> ft.ListView:
        logs = list_daily_logs(limit=14, db_path=self.db_path)
        latest = logs[-1] if logs else {
            "log_date": date.today().isoformat(),
            "energy_level": "medium",
            "focus_minutes": 0,
            "focus_target_minutes": DEFAULT_FOCUS_TARGET_MINUTES,
            "consistency_score": 0.0,
            "sleep_hours": 7.5,
        }
        score_val = float(latest["consistency_score"])
        rolling_7d = rolling_focus_average(logs, window=7)
        streak = compute_discomfort_streak(logs)
        guardrail = self._current_guardrail()
        eff_target = effective_focus_target(
            int(latest.get("focus_target_minutes", DEFAULT_FOCUS_TARGET_MINUTES)),
            str(latest.get("energy_level", "medium")),
        )
        critiques = list_critiques(limit=100, db_path=self.db_path)
        flaw_counts = count_cognitive_flaws(critiques)

        kpi_specs = [
            (
                _radial_ring_gauge(score_val / 100.0, f"{score_val:.0f}", ACCENT_CYAN),
                "CONSISTENCY SCORE",
                f"{score_val:.1f} / 100",
                f"Target: {eff_target:.0f}m ({'0.60x low-energy' if latest['energy_level'] == 'low' else '1.0x nominal'})",
                ACCENT_CYAN,
            ),
            (
                _radial_ring_gauge(rolling_7d / 180.0, f"{rolling_7d:.0f}m", ACCENT_EMERALD),
                "7-DAY ROLLING FOCUS",
                f"{rolling_7d:.1f} min",
                "Trailing 7-day mean execution",
                ACCENT_EMERALD,
            ),
            (
                _radial_ring_gauge(min(streak / 7.0, 1.0), f"{streak}d", ACCENT_AMBER),
                "DISCOMFORT STREAK",
                f"{streak} days",
                "Contiguous high-friction reps",
                ACCENT_AMBER,
            ),
            (
                _radial_ring_gauge(
                    0.35 if guardrail.triggered else 1.0,
                    "GATE" if guardrail.triggered else "OK",
                    ACCENT_CRIMSON if guardrail.triggered else ACCENT_EMERALD,
                ),
                "RECOVERY GUARDRAIL",
                "GATED" if guardrail.triggered else "NOMINAL",
                guardrail.reason,
                ACCENT_CRIMSON if guardrail.triggered else ACCENT_EMERALD,
            ),
        ]

        kpi_cards: list[ft.Control] = []
        for ring, label, big_val, sub, accent in kpi_specs:
            card = _card_container(
                ft.Row(
                    controls=[
                        ring,
                        ft.Column(
                            controls=[
                                ft.Text(label, size=10, weight=ft.FontWeight.BOLD, color=accent),
                                ft.Text(big_val, size=20, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                                ft.Text(sub, size=11, color=TEXT_MUTED),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                accent_left=accent,
                padding=14,
            )
            card.col = {"xs": 12, "sm": 6, "xl": 3}
            kpi_cards.append(card)

        checkin_card = _card_container(
            ft.Column(
                controls=[
                    ft.Text("Log / Update Today's Operational Telemetry", size=15, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                    ft.Row(
                        controls=[
                            self.log_energy_dropdown,
                            self.log_focus_input,
                            self.log_sleep_input,
                            self.log_discomfort_switch,
                        ],
                        wrap=True,
                        spacing=12,
                    ),
                    ft.Row(
                        controls=[
                            self.log_notes_input,
                            ft.FilledButton(
                                content="Save Daily Log",
                                icon=ft.Icons.SAVE,
                                bgcolor=ACCENT_EMERALD,
                                color=BG_CANVAS,
                                on_click=self.save_daily_telemetry,
                            ),
                        ],
                        wrap=True,
                        spacing=12,
                    ),
                ],
                spacing=12,
            )
        )

        series = rolling_focus_series(logs, window=7)[-7:]
        vertical_chart = self._build_vertical_focus_chart(series)

        flaw_palette = (ACCENT_CRIMSON, ACCENT_AMBER, ACCENT_VIOLET, ACCENT_CYAN, ACCENT_EMERALD)
        flaw_rows: list[ft.Control] = []
        for idx, item in enumerate(flaw_counts[:6]):
            f_color = flaw_palette[idx % len(flaw_palette)]
            flaw_rows.append(
                ft.Container(
                    content=ft.Column(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.Text(str(item["flaw"]).title(), size=13, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
                                    _badge(f"{item['count']}x  ({item['proportion'] * 100:.1f}%)", f_color),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.ProgressBar(
                                value=float(item["proportion"]),
                                color=f_color,
                                bgcolor=BG_CANVAS,
                                bar_height=8,
                                border_radius=4,
                            ),
                        ],
                        spacing=6,
                    ),
                    padding=ft.Padding.all(10),
                    border_radius=8,
                    bgcolor=BG_ELEVATED,
                )
            )

        chart_col_left = _card_container(
            ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.TRENDING_UP, color=ACCENT_CYAN, size=18),
                            ft.Text("7-Day Focus & Consistency Trajectory", size=15, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                        ],
                        spacing=8,
                    ),
                    vertical_chart,
                ],
                spacing=12,
            )
        )
        chart_col_left.col = {"xs": 12, "lg": 7}

        chart_col_right = _card_container(
            ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.ANALYTICS, color=ACCENT_AMBER, size=18),
                            ft.Text("Recurring Cognitive Flaw Distribution", size=15, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                        ],
                        spacing=8,
                    ),
                    *(flaw_rows or [ft.Text("No critiques logged yet.", size=12, color=TEXT_MUTED)]),
                ],
                spacing=10,
            )
        )
        chart_col_right.col = {"xs": 12, "lg": 5}

        return ft.ListView(
            controls=[
                _hero_banner(
                    icon=ft.Icons.ANALYTICS,
                    title="Daily Telemetry & Cognitive Flaw Analytics",
                    subtitle="Energy-aware 0-100 consistency scoring (60% focus target scaling on low-energy days) and longitudinal bias tracking.",
                    accent=ACCENT_EMERALD,
                ),
                ft.ResponsiveRow(controls=kpi_cards, spacing=12, run_spacing=12),
                ft.ResponsiveRow(controls=[chart_col_left, chart_col_right], spacing=12, run_spacing=12),
                checkin_card,
            ],
            spacing=16,
            padding=ft.Padding.all(22),
            expand=True,
        )

    # --- View 2: Trait Forge ---

    def _build_trait_forge_view(self) -> ft.ListView:
        habits = list_trait_habits(db_path=self.db_path)
        total_count = max(len(habits), 1)
        completed_count = sum(1 for h in habits if h["completed_today"])
        completion_ratio = completed_count / total_count

        habit_cards: list[ft.Control] = []
        for habit in habits:
            hid = int(habit["id"])
            is_done = bool(habit["completed_today"])
            accent = ACCENT_EMERALD if is_done else BORDER_SUBTLE
            card = _card_container(
                ft.Column(
                    controls=[
                        ft.Row(
                            controls=[
                                ft.Checkbox(
                                    label=str(habit["title"]),
                                    value=is_done,
                                    active_color=ACCENT_EMERALD,
                                    on_change=lambda e, target_id=hid: self.handle_habit_toggle(
                                        target_id, bool(e.control.value)
                                    ),
                                ),
                                ft.Row(
                                    controls=[
                                        _badge(str(habit["trait_category"]), ACCENT_CYAN),
                                        _badge(
                                            f"{habit['streak_days']}d streak",
                                            ACCENT_EMERALD if is_done else ACCENT_AMBER,
                                        ),
                                    ],
                                    spacing=6,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            wrap=True,
                        ),
                        ft.Text(f"Protocol: {habit['protocol']}", size=12, color=TEXT_PRIMARY),
                        ft.Container(
                            content=ft.Text(
                                f"Anti-Sycophancy Self-Check: {habit['anti_sycophancy_cue']}",
                                size=12,
                                color=ACCENT_AMBER,
                            ),
                            padding=ft.Padding.all(10),
                            border_radius=8,
                            bgcolor=BG_ELEVATED,
                        ),
                    ],
                    spacing=8,
                ),
                border_color=accent,
                accent_left=ACCENT_EMERALD if is_done else ACCENT_CYAN,
            )
            card.col = {"xs": 12, "lg": 6}
            habit_cards.append(card)

        add_card = _card_container(
            ft.Column(
                controls=[
                    ft.Text("Forge Custom High-Composure Protocol", size=15, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                    ft.Row(controls=[self.new_habit_title, self.new_habit_category], wrap=True, spacing=10),
                    ft.Row(controls=[self.new_habit_protocol]),
                    ft.Row(
                        controls=[
                            self.new_habit_cue,
                            ft.FilledButton(
                                content="Add Protocol",
                                icon=ft.Icons.ADD,
                                bgcolor=ACCENT_CYAN,
                                color=BG_CANVAS,
                                on_click=self.handle_add_habit,
                            ),
                        ],
                        wrap=True,
                        spacing=10,
                    ),
                ],
                spacing=10,
            )
        )

        return ft.ListView(
            controls=[
                _hero_banner(
                    icon=ft.Icons.BOLT,
                    title="Trait Forge — High-Composure Protocols",
                    subtitle="Daily adversarial resilience & deep-execution habits. Checking off items updates today's Consistency Score live.",
                    trailing=_radial_ring_gauge(
                        completion_ratio,
                        f"{completed_count}/{len(habits)}",
                        ACCENT_EMERALD,
                        size=58,
                    ),
                    accent=ACCENT_AMBER,
                ),
                ft.ResponsiveRow(controls=habit_cards, spacing=12, run_spacing=12),
                add_card,
            ],
            spacing=16,
            padding=ft.Padding.all(22),
            expand=True,
        )

    # --- View 3: Tech Roadmap ---

    def _build_roadmap_view(self) -> ft.ListView:
        track_arg = None if self.roadmap_track_filter == "All" else self.roadmap_track_filter
        nodes = list_roadmap_nodes(track=track_arg, db_path=self.db_path)
        all_nodes = list_roadmap_nodes(db_path=self.db_path)
        mastered_count = sum(1 for n in all_nodes if n["status"] == "mastered")
        in_prog_count = sum(1 for n in all_nodes if n["status"] == "in_progress")
        mastery_ratio = mastered_count / max(len(all_nodes), 1)

        filter_row = _card_container(
            ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Row(
                                controls=[
                                    ft.FilledButton(
                                        content="All Tracks (12)",
                                        on_click=lambda _: self.set_roadmap_filter("All"),
                                    )
                                    if self.roadmap_track_filter == "All"
                                    else ft.OutlinedButton(
                                        content="All Tracks (12)",
                                        on_click=lambda _: self.set_roadmap_filter("All"),
                                    ),
                                    ft.FilledButton(
                                        content="Systems (6)",
                                        on_click=lambda _: self.set_roadmap_filter("Systems"),
                                    )
                                    if self.roadmap_track_filter == "Systems"
                                    else ft.OutlinedButton(
                                        content="Systems (6)",
                                        on_click=lambda _: self.set_roadmap_filter("Systems"),
                                    ),
                                    ft.FilledButton(
                                        content="AI/ML (6)",
                                        on_click=lambda _: self.set_roadmap_filter("AI/ML"),
                                    )
                                    if self.roadmap_track_filter == "AI/ML"
                                    else ft.OutlinedButton(
                                        content="AI/ML (6)",
                                        on_click=lambda _: self.set_roadmap_filter("AI/ML"),
                                    ),
                                ],
                                wrap=True,
                                spacing=8,
                            ),
                            ft.Row(
                                controls=[
                                    _badge(f"Mastered: {mastered_count}/12", ACCENT_EMERALD),
                                    _badge(f"In Progress: {in_prog_count}/12", ACCENT_CYAN),
                                ],
                                spacing=8,
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        wrap=True,
                    ),
                    ft.ProgressBar(
                        value=mastery_ratio,
                        color=ACCENT_EMERALD,
                        bgcolor=BG_ELEVATED,
                        bar_height=8,
                        border_radius=4,
                    ),
                ],
                spacing=10,
            ),
            padding=14,
        )

        status_colors = {
            "mastered": ACCENT_EMERALD,
            "in_progress": ACCENT_CYAN,
            "locked": TEXT_MUTED,
        }
        next_status_cycle = {
            "locked": "in_progress",
            "in_progress": "mastered",
            "mastered": "locked",
        }

        node_cards: list[ft.Control] = []
        for node in nodes:
            nid = int(node["id"])
            st = str(node["status"])
            accent = status_colors.get(st, TEXT_MUTED)
            nxt = next_status_cycle[st]
            skill_pills = [
                _badge(s.strip(), ACCENT_VIOLET, BG_CANVAS)
                for s in str(node["essential_skills"]).split(";")
                if s.strip()
            ]

            pros_box = ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Text("PROS / LEVERAGE", size=10, weight=ft.FontWeight.BOLD, color=ACCENT_EMERALD),
                        ft.Text(str(node["pros"]), size=12, color=TEXT_PRIMARY),
                    ],
                    spacing=4,
                ),
                padding=ft.Padding.all(10),
                border_radius=8,
                bgcolor=BG_ELEVATED,
                col={"xs": 12, "sm": 6},
            )
            cons_box = ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Text("CONS / FAILURE MODES", size=10, weight=ft.FontWeight.BOLD, color=ACCENT_AMBER),
                        ft.Text(str(node["cons"]), size=12, color=TEXT_PRIMARY),
                    ],
                    spacing=4,
                ),
                padding=ft.Padding.all(10),
                border_radius=8,
                bgcolor=BG_ELEVATED,
                col={"xs": 12, "sm": 6},
            )

            card = _card_container(
                ft.Column(
                    controls=[
                        ft.Row(
                            controls=[
                                ft.Text(
                                    f"#{node['order_index']:02d}  {node['title']}",
                                    size=15,
                                    weight=ft.FontWeight.BOLD,
                                    color=TEXT_PRIMARY,
                                    expand=True,
                                ),
                                ft.Row(
                                    controls=[
                                        _badge(str(node["track"]), ACCENT_CYAN),
                                        _badge(st.replace("_", " ").upper(), accent),
                                        ft.OutlinedButton(
                                            content=f"Set {nxt.replace('_', ' ').title()}",
                                            on_click=lambda _, target_id=nid, target_st=nxt: self.cycle_roadmap_status(
                                                target_id, target_st
                                            ),
                                        ),
                                    ],
                                    spacing=6,
                                    wrap=True,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            wrap=True,
                        ),
                        ft.ResponsiveRow(controls=[pros_box, cons_box], spacing=8, run_spacing=8),
                        ft.Row(controls=skill_pills, wrap=True, spacing=6),
                        ft.Container(
                            content=ft.Row(
                                controls=[
                                    ft.Icon(ft.Icons.ROCKET_LAUNCH, color=ACCENT_CYAN, size=15),
                                    ft.Text(
                                        f"Proof-of-Work Artifact: {node['mastery_artifact']}",
                                        size=12,
                                        color=TEXT_MUTED,
                                        expand=True,
                                    ),
                                ],
                                spacing=8,
                            ),
                            padding=ft.Padding.all(10),
                            border_radius=8,
                            bgcolor=BG_CANVAS,
                        ),
                    ],
                    spacing=10,
                ),
                border_color=accent if st == "mastered" else BORDER_SUBTLE,
                accent_left=accent,
            )
            card.col = {"xs": 12, "xl": 6}
            node_cards.append(card)

        return ft.ListView(
            controls=[
                _hero_banner(
                    icon=ft.Icons.ACCOUNT_TREE,
                    title="Tech Roadmap — Systems & AI/ML Mastery",
                    subtitle="12 first-principles engineering nodes with architectural tradeoffs, essential skills, and proof-of-work deliverables.",
                    trailing=_radial_ring_gauge(mastery_ratio, f"{int(mastery_ratio * 100)}%", ACCENT_EMERALD, size=58),
                    accent=ACCENT_VIOLET,
                ),
                filter_row,
                ft.ResponsiveRow(controls=node_cards, spacing=12, run_spacing=12),
            ],
            spacing=16,
            padding=ft.Padding.all(22),
            expand=True,
        )

    def build_active_view(self) -> ft.ListView:
        if self.selected_view_index == 0:
            return self._build_critique_view()
        if self.selected_view_index == 1:
            return self._build_daily_stats_view()
        if self.selected_view_index == 2:
            return self._build_trait_forge_view()
        return self._build_roadmap_view()

    def build_navigation_rail(self) -> ft.NavigationRail:
        """Desktop Linux NavigationRail."""
        return ft.NavigationRail(
            selected_index=self.selected_view_index,
            label_type=ft.NavigationRailLabelType.ALL,
            min_width=96,
            min_extended_width=184,
            bgcolor=BG_SURFACE,
            indicator_color=BG_HERO_END,
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationRailDestination(
                    icon=ft.Icons.PSYCHOLOGY,
                    selected_icon=ft.Icons.PSYCHOLOGY,
                    label="Critique",
                ),
                ft.NavigationRailDestination(
                    icon=ft.Icons.ANALYTICS,
                    selected_icon=ft.Icons.ANALYTICS,
                    label="Daily Stats",
                ),
                ft.NavigationRailDestination(
                    icon=ft.Icons.BOLT,
                    selected_icon=ft.Icons.BOLT,
                    label="Trait Forge",
                ),
                ft.NavigationRailDestination(
                    icon=ft.Icons.ACCOUNT_TREE,
                    selected_icon=ft.Icons.ACCOUNT_TREE,
                    label="Roadmap",
                ),
            ],
        )

    def build_navigation_bar(self) -> ft.NavigationBar:
        """Android mobile NavigationBar."""
        return ft.NavigationBar(
            selected_index=self.selected_view_index,
            bgcolor=BG_SURFACE,
            indicator_color=BG_HERO_END,
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.PSYCHOLOGY, label="Critique"),
                ft.NavigationBarDestination(icon=ft.Icons.ANALYTICS, label="Daily Stats"),
                ft.NavigationBarDestination(icon=ft.Icons.BOLT, label="Trait Forge"),
                ft.NavigationBarDestination(icon=ft.Icons.ACCOUNT_TREE, label="Roadmap"),
            ],
        )

    def render(self) -> None:
        """Rebuild responsive shell switching NavigationRail (Linux) vs NavigationBar (Android)."""
        top_bar = self._build_top_bar()
        active_content = ft.Container(
            content=self.build_active_view(),
            expand=True,
            bgcolor=BG_CANVAS,
        )

        if is_mobile_layout(self.page):
            self.page.navigation_bar = self.build_navigation_bar()
            body: ft.Control = active_content
        else:
            self.page.navigation_bar = None
            rail = self.build_navigation_rail()
            body = ft.Row(
                controls=[
                    rail,
                    ft.VerticalDivider(width=1, color=BORDER_SUBTLE),
                    active_content,
                ],
                spacing=0,
                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                expand=True,
            )

        self.root_container.content = ft.Column(
            controls=[top_bar, body],
            spacing=0,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            expand=True,
        )
        self._safe_update()


def build_app(page: ft.Page, db_path: str | Path = DEFAULT_DB_PATH) -> DialecticOSApp:
    """Instantiate and mount the DIALECTIC OS UI on a Flet Page."""
    app = DialecticOSApp(page=page, db_path=db_path)
    app.mount()
    return app


def main(page: ft.Page) -> None:
    """Flet cross-platform entry point."""
    build_app(page)


if __name__ == "__main__":
    assets_path = Path(__file__).resolve().parent / "assets"
    ft.run(main, assets_dir=str(assets_path) if assets_path.exists() else "assets")
