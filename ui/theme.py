"""Calm adaptive Dark & Light design tokens and zero-deprecation Flet 1.2 input helpers."""

from __future__ import annotations

from dataclasses import dataclass
import flet as ft


@dataclass(frozen=True)
class ThemePalette:
    """Semantic color palette for full-bleed adaptive Dark and Light chat surfaces."""

    name: str
    is_dark: bool
    bg: str
    surface: str
    elevated: str
    drawer_bg: str
    user_bubble: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_soft: str
    adversary: str
    amber: str
    emerald: str
    code_bg: str
    code_header: str
    code_text: str


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    bg="#0B0E14",
    surface="#121722",
    elevated="#192131",
    drawer_bg="#0E121B",
    user_bubble="#1B263B",
    border="#222D40",
    border_strong="#334155",
    text_primary="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#7C8BA1",
    accent="#38BDF8",
    accent_soft="#132A3E",
    adversary="#F43F5E",
    amber="#F59E0B",
    emerald="#10B981",
    code_bg="#070A0F",
    code_header="#111723",
    code_text="#E2E8F0",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    bg="#F8FAFC",
    surface="#FFFFFF",
    elevated="#F1F5F9",
    drawer_bg="#F1F5F9",
    user_bubble="#E2E8F0",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    accent="#0284C7",
    accent_soft="#E0F2FE",
    adversary="#E11D48",
    amber="#D97706",
    emerald="#059669",
    code_bg="#0F172A",
    code_header="#1E293B",
    code_text="#F1F5F9",
)

MODE_BADGE_META: dict[str, tuple[str, str]] = {
    "standard": ("Standard", "#38BDF8"),
    "adversary": ("Adversary · No-Sycophancy", "#F43F5E"),
    "socratic": ("Socratic", "#A855F7"),
    "systems": ("Systems", "#10B981"),
}

STARTER_PROMPTS: tuple[dict[str, str], ...] = (
    {
        "tag": "HARSH SELF-CRITIQUE",
        "mode": "adversary",
        "title": "Stress-test a risky shortcut",
        "prompt": (
            "We plan to skip automated integration tests for two months so we can hit our launch date faster. "
            "Tear apart our hidden assumptions without any flattery."
        ),
    },
    {
        "tag": "SOCRATIC DECONSTRUCTION",
        "mode": "socratic",
        "title": "Audit an ML evaluation claim",
        "prompt": (
            "Our fine-tuned model scored 94% on twenty curated prompts we tested yesterday, so we are ready for "
            "production rollout. Question our premises."
        ),
    },
    {
        "tag": "SYSTEMS ARCHITECTURE",
        "mode": "systems",
        "title": "Compare monolith vs. microservices",
        "prompt": (
            "We have three engineers and 2,000 daily active users, and we want to split our SQLite/Python backend "
            "into six Kubernetes microservices. Analyze the latency and operational trade-offs."
        ),
    },
)


def resolve_palette(theme_pref: str, page: ft.Page | None = None) -> ThemePalette:
    """Resolve Dark or Light palette from user preference (`system`, `dark`, `light`)."""
    pref = (theme_pref or "dark").strip().lower()
    if pref == "light":
        return LIGHT_PALETTE
    if pref == "dark":
        return DARK_PALETTE
    brightness = getattr(page, "platform_brightness", None)
    if brightness == ft.Brightness.LIGHT:
        return LIGHT_PALETTE
    return DARK_PALETTE


def make_outlined_input(
    palette: ThemePalette,
    *,
    label: str | None = None,
    hint_text: str | None = None,
    value: str = "",
    password: bool = False,
    can_reveal_password: bool = False,
    multiline: bool = False,
    min_lines: int = 1,
    max_lines: int | None = 1,
    dense: bool = True,
    expand: bool = False,
    width: float | None = None,
    on_change: ft.ControlEventHandler[ft.TextField] | None = None,
    on_submit: ft.ControlEventHandler[ft.TextField] | None = None,
) -> ft.TextField:
    """Create a zero-deprecation Flet 1.2 TextField with uniform OutlineInputBorder."""
    return ft.TextField(
        label=label,
        hint_text=hint_text,
        value=value,
        password=password,
        can_reveal_password=can_reveal_password,
        multiline=multiline,
        min_lines=min_lines,
        max_lines=max_lines,
        dense=dense,
        expand=expand,
        width=width,
        filled=True,
        fill_color=palette.elevated,
        color=palette.text_primary,
        hint_style=ft.TextStyle(color=palette.text_muted, size=13),
        label_style=ft.TextStyle(color=palette.text_muted, size=12),
        text_size=13,
        border=ft.OutlineInputBorder(
            border_radius=10,
            side=ft.BorderSide(1, palette.border_strong),
        ),
        on_change=on_change,
        on_submit=on_submit,
    )
