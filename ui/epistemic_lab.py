"""Secondary 'Epistemic Lab' research views (Critique Lab, Daily Stats, Trait Forge, Tech Roadmap).

Preserves 100% of AGENTS.md research modules (`daily_logs`, `trait_habits`, `roadmap_nodes`,
`critiques`) tucked inside the secondary Lab drawer so the primary Home screen stays pure chat.
"""

from __future__ import annotations

from typing import Any

import flet as ft

from core.analytics import (
    compute_discomfort_streak,
    count_cognitive_flaws,
    effective_focus_target,
    rolling_focus_average,
)
from core.db import list_critiques, list_daily_logs, list_roadmap_nodes, list_trait_habits
from ui.theme import ThemePalette


def build_lab_critique_view(app: Any, palette: ThemePalette) -> ft.ListView:
    """View 0 in Epistemic Lab: Structured single-claim ablation tester."""
    recent = list_critiques(limit=8, db_path=app.db_path)
    preset_buttons = [
        ft.OutlinedButton(
            content=str(p["label"]),
            on_click=lambda _, item=p: app.load_preset_claim(item, auto_run=False),
        )
        for p in app.sample_presets
    ]

    result_cards: list[ft.Control] = []
    if app.last_outcome is not None:
        c = app.last_outcome.critique
        for label, text in (
            ("Steelman", c.steelman),
            ("Hidden Assumption", c.hidden_assumption),
            ("Logical Flaw / Bias", c.logical_flaw_or_bias),
            ("Opposing Tradition", c.opposing_tradition),
            ("Counter-Argument", c.blunt_counter_argument),
            ("Falsification Test", c.falsification_test),
            ("Uncomfortable Question", c.uncomfortable_question),
        ):
            result_cards.append(
                ft.Container(
                    padding=10,
                    border_radius=8,
                    bgcolor=palette.elevated,
                    border=ft.Border.all(1, palette.border),
                    content=ft.Column(
                        spacing=3,
                        controls=[
                            ft.Text(label.upper(), size=10, weight=ft.FontWeight.W_700, color=palette.accent),
                            ft.Text(text, size=12.5, selectable=True, color=palette.text_primary),
                        ],
                    ),
                )
            )

    history_tiles = [
        ft.Container(
            padding=10,
            border_radius=8,
            bgcolor=palette.surface,
            border=ft.Border.all(1, palette.border),
            content=ft.Column(
                spacing=3,
                controls=[
                    ft.Text(str(item["claim_text"]), size=12.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                    ft.Text(
                        f"Flaw: {item['logical_flaw_or_bias']} · Test: {item['falsification_test']}",
                        size=11.5,
                        color=palette.text_secondary,
                    ),
                ],
            ),
        )
        for item in recent
    ]

    return ft.ListView(
        expand=True,
        padding=18,
        spacing=12,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Epistemic Lab · Structured Claim Tester", size=17, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(content="← Return to Chat", on_click=lambda _: app.toggle_epistemic_lab(False)),
                ],
            ),
            ft.Row(spacing=8, wrap=True, controls=preset_buttons),
            app.claim_input,
            ft.Row(
                spacing=8,
                wrap=True,
                controls=[
                    app.domain_dropdown,
                    app.energy_dropdown,
                    ft.FilledButton(
                        content="Execute Dialectic Critique",
                        icon=ft.Icons.BOLT_ROUNDED,
                        on_click=lambda _: app.execute_critique(),
                    ),
                    ft.OutlinedButton(content="Clear", on_click=lambda _: app.clear_claim_input()),
                ],
            ),
            *result_cards,
            ft.Text("Recent Lab Critiques", size=13, weight=ft.FontWeight.W_700, color=palette.text_muted),
            *history_tiles,
        ],
    )


def build_lab_daily_stats_view(app: Any, palette: ThemePalette) -> ft.ListView:
    """View 1 in Epistemic Lab: Energy-aware 0-100 Consistency Score & recurring cognitive flaws."""
    logs = list_daily_logs(limit=14, db_path=app.db_path)
    latest = logs[-1] if logs else {
        "consistency_score": 0.0,
        "energy_level": "medium",
        "focus_minutes": 0,
        "focus_target_minutes": 180,
    }
    avg_7d = rolling_focus_average(logs, window=7)
    streak = compute_discomfort_streak(logs)
    eff_target = effective_focus_target(int(latest["focus_target_minutes"]), str(latest["energy_level"]))

    critiques = list_critiques(limit=100, db_path=app.db_path)
    flaws = count_cognitive_flaws(critiques)[:6]
    flaw_rows = [
        ft.Text(f"• {f['flaw']}: {f['count']} ({int(round(f['proportion'] * 100))}%)", size=12.5, color=palette.text_secondary)
        for f in flaws
    ]

    return ft.ListView(
        expand=True,
        padding=18,
        spacing=12,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Epistemic Lab · Energy-Gated Consistency & Flaws", size=17, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(content="← Return to Chat", on_click=lambda _: app.toggle_epistemic_lab(False)),
                ],
            ),
            ft.Container(
                padding=14,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Text(
                    f"Consistency Score: {latest['consistency_score']}/100 · "
                    f"Effective Target: {eff_target} min ({latest['energy_level']} energy) · "
                    f"7d Avg Focus: {avg_7d} min · Discomfort Streak: {streak}d",
                    size=13,
                    font_family="monospace",
                    color=palette.accent,
                ),
            ),
            ft.Container(
                padding=14,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Text("Log Daily Operational Check-In", size=13.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                        ft.Row(spacing=8, wrap=True, controls=[app.log_energy_dropdown, app.log_discomfort_switch]),
                        ft.Row(spacing=8, controls=[app.log_focus_input, app.log_sleep_input]),
                        app.log_notes_input,
                        ft.FilledButton(content="Save Daily Check-In", on_click=lambda _: app.save_daily_telemetry()),
                    ],
                ),
            ),
            ft.Container(
                padding=14,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=6,
                    controls=[
                        ft.Text("Recurring Cognitive Flaw Distribution", size=13.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                        *(flaw_rows or [ft.Text("No flaws recorded yet.", size=12, color=palette.text_muted)]),
                    ],
                ),
            ),
        ],
    )


def build_lab_habits_view(app: Any, palette: ThemePalette) -> ft.ListView:
    """View 2 in Epistemic Lab: High-composure anti-sycophancy habit protocols."""
    habits = list_trait_habits(db_path=app.db_path)
    cards = [
        ft.Container(
            padding=12,
            border_radius=10,
            bgcolor=palette.surface,
            border=ft.Border.all(1, palette.emerald if int(h["completed_today"]) else palette.border),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Column(
                        spacing=3,
                        expand=True,
                        controls=[
                            ft.Text(f"{h['title']} ({h['streak_days']}d streak)", size=13.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                            ft.Text(str(h["protocol"]), size=12, color=palette.text_secondary),
                            ft.Text(f"Self-Check: {h['anti_sycophancy_cue']}", size=11.5, color=palette.accent),
                        ],
                    ),
                    ft.Checkbox(
                        value=bool(h["completed_today"]),
                        on_change=lambda e, hid=int(h["id"]): app.handle_habit_toggle(hid, bool(e.control.value)),
                    ),
                ],
            ),
        )
        for h in habits
    ]

    return ft.ListView(
        expand=True,
        padding=18,
        spacing=12,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Epistemic Lab · Trait Forge Protocols", size=17, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(content="← Return to Chat", on_click=lambda _: app.toggle_epistemic_lab(False)),
                ],
            ),
            *cards,
            ft.Container(
                padding=14,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=8,
                    controls=[
                        ft.Text("Add Custom Protocol", size=13.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                        ft.Row(spacing=8, controls=[app.new_habit_title, app.new_habit_category]),
                        app.new_habit_protocol,
                        app.new_habit_cue,
                        ft.FilledButton(content="Add Protocol", on_click=lambda _: app.handle_add_habit()),
                    ],
                ),
            ),
        ],
    )


def build_lab_roadmap_view(app: Any, palette: ThemePalette) -> ft.ListView:
    """View 3 in Epistemic Lab: 12-node Systems & AI/ML technical mastery roadmap."""
    track = None if app.roadmap_filter == "All" else app.roadmap_filter
    nodes = list_roadmap_nodes(track=track, db_path=app.db_path)
    next_state = {"locked": "in_progress", "in_progress": "mastered", "mastered": "locked"}

    cards = [
        ft.Container(
            padding=12,
            border_radius=10,
            bgcolor=palette.surface,
            border=ft.Border.all(1, palette.emerald if n["status"] == "mastered" else palette.border),
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(
                                f"[{n['track']}] {n['order_index']}. {n['title']}",
                                size=13.5,
                                weight=ft.FontWeight.W_600,
                                color=palette.text_primary,
                                expand=True,
                            ),
                            ft.OutlinedButton(
                                content=str(n["status"]).replace("_", " ").upper(),
                                on_click=lambda _, nid=int(n["id"]), st=str(n["status"]): app.cycle_roadmap_status(
                                    nid, next_state.get(st, "in_progress")
                                ),
                            ),
                        ],
                    ),
                    ft.Text(f"Skills: {n['essential_skills']}", size=11.5, color=palette.text_secondary),
                    ft.Text(f"Artifact: {n['mastery_artifact']}", size=11.5, color=palette.accent),
                ],
            ),
        )
        for n in nodes
    ]

    return ft.ListView(
        expand=True,
        padding=18,
        spacing=12,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Epistemic Lab · Systems & AI/ML Roadmap", size=17, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(content="← Return to Chat", on_click=lambda _: app.toggle_epistemic_lab(False)),
                ],
            ),
            ft.Row(
                spacing=8,
                controls=[
                    ft.OutlinedButton(content="All (12)", on_click=lambda _: app.set_roadmap_filter("All")),
                    ft.OutlinedButton(content="Systems (6)", on_click=lambda _: app.set_roadmap_filter("Systems")),
                    ft.OutlinedButton(content="AI/ML (6)", on_click=lambda _: app.set_roadmap_filter("AI/ML")),
                ],
            ),
            *cards,
        ],
    )
