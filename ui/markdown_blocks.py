"""Segmented Markdown + 1-tap Copy Code Block renderer and collapsible Dialectic Audit drawer."""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

import flet as ft

from ui.theme import ThemePalette

CODE_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n?([\s\S]*?)```")


def split_markdown_and_code_blocks(markdown_text: str) -> list[tuple[str, str, str]]:
    """Split Markdown into ordered segments: `('prose', '', text)` and `('code', lang, code)`."""
    text = markdown_text or ""
    if "```" not in text:
        return [("prose", "", text)]

    segments: list[tuple[str, str, str]] = []
    cursor = 0
    for match in CODE_FENCE_RE.finditer(text):
        start, end = match.span()
        if start > cursor:
            prose = text[cursor:start].strip("\n")
            if prose.strip():
                segments.append(("prose", "", prose))
        lang = (match.group(1) or "code").strip()
        code = match.group(2).rstrip("\n")
        segments.append(("code", lang, code))
        cursor = end

    if cursor < len(text):
        tail = text[cursor:].strip("\n")
        if tail.strip():
            segments.append(("prose", "", tail))

    return segments or [("prose", "", text)]


def render_rich_message_body(
    markdown_text: str,
    palette: ThemePalette,
    *,
    on_copy_code: Callable[[str], None],
    is_streaming: bool = False,
) -> ft.Column:
    """Render assistant Markdown prose interleaved with 1-tap copyable code cards."""
    display_text = (markdown_text or "") + (" |" if is_streaming else "")
    if not display_text.strip():
        display_text = "|" if is_streaming else "*(empty response)*"

    controls: list[ft.Control] = []
    for kind, lang, content in split_markdown_and_code_blocks(display_text):
        if kind == "code":
            controls.append(
                ft.Container(
                    bgcolor=palette.code_bg,
                    border=ft.Border.all(1, palette.border_strong),
                    border_radius=10,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=ft.Column(
                        spacing=0,
                        controls=[
                            ft.Container(
                                bgcolor=palette.code_header,
                                padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Text(
                                            lang.upper() or "CODE",
                                            size=11,
                                            weight=ft.FontWeight.W_600,
                                            color=palette.text_muted,
                                            font_family="monospace",
                                        ),
                                        ft.TextButton(
                                            content="Copy code",
                                            icon=ft.Icons.CONTENT_COPY_ROUNDED,
                                            on_click=lambda _, c=content: on_copy_code(c),
                                            style=ft.ButtonStyle(
                                                color=palette.accent,
                                                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                                            ),
                                        ),
                                    ],
                                ),
                            ),
                            ft.Container(
                                padding=12,
                                content=ft.Text(
                                    content,
                                    selectable=True,
                                    font_family="monospace",
                                    size=12.5,
                                    color=palette.code_text,
                                ),
                            ),
                        ],
                    ),
                )
            )
        else:
            controls.append(
                ft.Markdown(
                    value=content,
                    selectable=True,
                    extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                    code_theme=ft.MarkdownCodeTheme.ATOM_ONE_DARK,
                )
            )

    return ft.Column(spacing=10, tight=True, controls=controls)


def build_collapsible_audit_drawer(
    message_id: str,
    audit: Mapping[str, Any],
    palette: ThemePalette,
    *,
    expanded: bool,
    on_toggle: Callable[[str], None],
) -> ft.Control:
    """Build the calm expandable 'Dialectic Audit' drawer shown under structured critique replies."""
    contradiction = int(audit.get("contradiction_detected", 0)) == 1
    flaw = str(audit.get("logical_flaw_or_bias") or "Epistemic Audit")
    chevron = ft.Icons.KEYBOARD_ARROW_UP_ROUNDED if expanded else ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED

    header_badges: list[ft.Control] = [
        ft.Icon(ft.Icons.SHIELD_OUTLINED, size=14, color=palette.adversary),
        ft.Text(
            "Dialectic Audit",
            size=12,
            weight=ft.FontWeight.W_600,
            color=palette.text_primary,
        ),
        ft.Container(
            padding=ft.Padding.symmetric(horizontal=7, vertical=2),
            border_radius=6,
            bgcolor=palette.elevated,
            content=ft.Text(flaw, size=11, color=palette.text_secondary),
        ),
    ]
    if contradiction:
        header_badges.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                border_radius=6,
                bgcolor="#3B1D0A" if palette.is_dark else "#FEF3C7",
                content=ft.Row(
                    spacing=3,
                    tight=True,
                    controls=[
                        ft.Icon(ft.Icons.BOLT_ROUNDED, size=13, color=palette.amber),
                        ft.Text(
                            "Contradiction",
                            size=11,
                            weight=ft.FontWeight.W_600,
                            color=palette.amber,
                        ),
                    ],
                ),
            )
        )

    header_row = ft.Container(
        ink=True,
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=10, vertical=7),
        on_click=lambda _: on_toggle(message_id),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Row(spacing=6, wrap=True, controls=header_badges),
                ft.Icon(chevron, size=18, color=palette.text_muted),
            ],
        ),
    )

    body_controls: list[ft.Control] = [header_row]
    if expanded:
        rows_spec = (
            ("Steelman", str(audit.get("steelman", "")), palette.accent),
            ("Hidden Assumption", str(audit.get("hidden_assumption", "")), palette.amber),
            ("Logical Flaw / Bias", flaw, palette.adversary),
            ("Opposing Tradition", str(audit.get("opposing_tradition", "")), palette.text_secondary),
            ("Falsification Test", str(audit.get("falsification_test", "")), palette.emerald),
            ("Uncomfortable Question", str(audit.get("uncomfortable_question", "")), palette.adversary),
        )
        detail_items: list[ft.Control] = []
        if contradiction and audit.get("contradiction_note"):
            detail_items.append(
                ft.Container(
                    padding=8,
                    border_radius=8,
                    bgcolor="#2D1809" if palette.is_dark else "#FFFBEB",
                    border=ft.Border.all(1, palette.amber),
                    content=ft.Text(
                        f"Prior Commitment Conflict: {audit['contradiction_note']}",
                        size=12,
                        color=palette.amber,
                    ),
                )
            )
        for title, val, dot_color in rows_spec:
            if not val:
                continue
            detail_items.append(
                ft.Column(
                    spacing=2,
                    tight=True,
                    controls=[
                        ft.Text(
                            title.upper(),
                            size=10,
                            weight=ft.FontWeight.W_700,
                            color=dot_color,
                            font_family="monospace",
                        ),
                        ft.Text(val, size=12.5, selectable=True, color=palette.text_primary),
                    ],
                )
            )
        body_controls.append(ft.Divider(height=1, color=palette.border))
        body_controls.append(
            ft.Container(
                padding=ft.Padding.only(left=12, right=12, top=8, bottom=12),
                content=ft.Column(spacing=9, tight=True, controls=detail_items),
            )
        )

    return ft.Container(
        bgcolor=palette.surface,
        border=ft.Border.all(1, palette.border),
        border_radius=10,
        content=ft.Column(spacing=0, tight=True, controls=body_controls),
    )
