"""Thread Drawer (FTS5 search, pins, folders, export), Memory Vault, Onboarding, and Settings/Billing sheets."""

from __future__ import annotations

from typing import Any

import flet as ft

from core.billing import PLAY_SUBSCRIPTION_SKUS, evaluate_entitlement
from core.db import get_entitlement, get_usage_rollup, get_workspace
from core.memory import list_memories
from core.secrets import SUPPORTED_BYOK_PROVIDERS, mask_secret
from ui.theme import ThemePalette, make_outlined_input

PRIVACY_POLICY_URL = "https://dialecticos.org/privacy"
TERMS_OF_SERVICE_URL = "https://dialecticos.org/terms"
ACCOUNT_DELETION_URL = "https://dialecticos.org/delete-account"


def build_onboarding_card(app: Any, palette: ThemePalette) -> ft.Control:
    """30-second first-run setup banner: pick routing preference, opt-in memory, and review non-clinical notice."""
    ws = get_workspace("default", db_path=app.db_path) or {"memory_opt_in": 0}
    mem_enabled = int(ws.get("memory_opt_in", 0)) == 1

    return ft.Container(
        margin=ft.Margin.only(bottom=14),
        padding=16,
        border_radius=14,
        bgcolor=palette.surface,
        border=ft.Border.all(1, palette.accent),
        content=ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, size=18, color=palette.accent),
                                ft.Text(
                                    "30-Second Setup · Dialectic OS",
                                    size=14,
                                    weight=ft.FontWeight.W_700,
                                    color=palette.text_primary,
                                ),
                            ],
                        ),
                        ft.TextButton(
                            content="Start Chatting →",
                            on_click=lambda _: app.complete_onboarding(),
                            style=ft.ButtonStyle(color=palette.accent),
                        ),
                    ],
                ),
                ft.Text(
                    "Calm conversation by default, rigorous anti-sycophancy audits when you need pushback. "
                    "Chats stay local in SQLite; BYOK keys stay in your OS secure keystore.",
                    size=12.5,
                    color=palette.text_secondary,
                ),
                ft.Row(
                    spacing=8,
                    wrap=True,
                    controls=[
                        ft.OutlinedButton(
                            content=f"Theme: {app.theme_pref.title()}",
                            icon=ft.Icons.BRIGHTNESS_6_ROUNDED,
                            on_click=lambda _: app.cycle_theme(),
                        ),
                        ft.OutlinedButton(
                            content=f"Memory: {'Opted In' if mem_enabled else 'Off (Private)'}",
                            icon=ft.Icons.PSYCHOLOGY_ALT_OUTLINED,
                            on_click=lambda _: app.toggle_workspace_memory(not mem_enabled),
                        ),
                        ft.OutlinedButton(
                            content="Configure BYOK / Proxy / Ollama",
                            icon=ft.Icons.KEY_ROUNDED,
                            on_click=lambda _: app.open_overlay_panel("settings"),
                        ),
                    ],
                ),
                ft.Text(
                    "Non-Clinical & AI Notice: Outputs are AI-generated epistemic critiques and may contain errors. "
                    "Dialectic never provides medical, psychiatric, or crisis diagnosis.",
                    size=11,
                    color=palette.text_muted,
                ),
            ],
        ),
    )


def build_thread_drawer_panel(app: Any, palette: ThemePalette, *, width: float = 285) -> ft.Container:
    """Left sidebar / drawer with instant FTS5 search, Pinned threads, Folder/Tag filters, and secondary vaults."""
    chats = app.get_filtered_threads()
    pinned = [c for c in chats if int(c.get("is_pinned", 0)) == 1]
    recent = [c for c in chats if int(c.get("is_pinned", 0)) != 1]

    all_folders = sorted({str(c.get("folder", "")).strip() for c in app.list_all_threads() if str(c.get("folder", "")).strip()})

    filter_chips: list[ft.Control] = [
        ft.Container(
            padding=ft.Padding.symmetric(horizontal=9, vertical=4),
            border_radius=12,
            bgcolor=palette.accent_soft if not app.active_folder_filter and not app.pinned_only_filter else palette.elevated,
            on_click=lambda _: app.set_thread_filter(folder=None, pinned_only=False),
            content=ft.Text("All", size=11, color=palette.accent if not app.active_folder_filter and not app.pinned_only_filter else palette.text_secondary),
        ),
        ft.Container(
            padding=ft.Padding.symmetric(horizontal=9, vertical=4),
            border_radius=12,
            bgcolor=palette.accent_soft if app.pinned_only_filter else palette.elevated,
            on_click=lambda _: app.set_thread_filter(folder=None, pinned_only=not app.pinned_only_filter),
            content=ft.Text("Pinned", size=11, color=palette.accent if app.pinned_only_filter else palette.text_secondary),
        ),
    ]
    for folder_name in all_folders[:5]:
        is_sel = app.active_folder_filter == folder_name
        filter_chips.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=9, vertical=4),
                border_radius=12,
                bgcolor=palette.accent_soft if is_sel else palette.elevated,
                on_click=lambda _, f=folder_name: app.set_thread_filter(folder=None if is_sel else f, pinned_only=False),
                content=ft.Text(f"#{folder_name}", size=11, color=palette.accent if is_sel else palette.text_secondary),
            )
        )

    def _thread_tile(chat: dict[str, Any]) -> ft.Control:
        cid = str(chat["id"])
        is_active = cid == app.active_chat_id and app.active_overlay is None and not app.epistemic_lab_open
        is_pin = int(chat.get("is_pinned", 0)) == 1
        snippet = str(chat.get("match_snippet") or "").strip()
        folder_tag = str(chat.get("folder") or "").strip()

        sub_parts = [str(chat.get("mode", "adversary")).title()]
        if folder_tag:
            sub_parts.append(f"#{folder_tag}")
        subtitle = snippet if snippet else " · ".join(sub_parts)

        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            border_radius=10,
            bgcolor=palette.elevated if is_active else "transparent",
            border=ft.Border.all(1, palette.border_strong if is_active else "transparent"),
            on_click=lambda _, target=cid: app.open_chat(target),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Column(
                        spacing=2,
                        expand=True,
                        tight=True,
                        controls=[
                            ft.Row(
                                spacing=4,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    *( [ft.Icon(ft.Icons.PUSH_PIN_ROUNDED, size=12, color=palette.accent)] if is_pin else [] ),
                                    ft.Text(
                                        str(chat.get("title") or "New Dialectic"),
                                        size=13,
                                        expand=True,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                        weight=ft.FontWeight.W_600 if is_active else ft.FontWeight.W_400,
                                        color=palette.text_primary,
                                    ),
                                ],
                            ),
                            ft.Text(
                                subtitle,
                                size=11,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                                color=palette.text_muted,
                            ),
                        ],
                    ),
                    ft.PopupMenuButton(
                        icon=ft.Icons.MORE_HORIZ_ROUNDED,
                        icon_size=16,
                        icon_color=palette.text_muted,
                        tooltip="Thread options",
                        items=[
                            ft.PopupMenuItem(
                                content="Unpin thread" if is_pin else "Pin thread",
                                icon=ft.Icons.PUSH_PIN_OUTLINED,
                                on_click=lambda _, target=cid, pin=not is_pin: app.toggle_pin_chat(target, pin),
                            ),
                            ft.PopupMenuItem(
                                content="Tag folder: Research" if folder_tag != "Research" else "Clear folder",
                                icon=ft.Icons.FOLDER_OUTLINED,
                                on_click=lambda _, target=cid, cur=folder_tag: app.set_chat_folder(
                                    target, "" if cur == "Research" else "Research"
                                ),
                            ),
                            ft.PopupMenuItem(
                                content="Export Markdown (.md)",
                                icon=ft.Icons.DOWNLOAD_ROUNDED,
                                on_click=lambda _, target=cid: app.export_thread(target, fmt="md"),
                            ),
                            ft.PopupMenuItem(
                                content="Export JSON (.json)",
                                icon=ft.Icons.DATA_OBJECT_ROUNDED,
                                on_click=lambda _, target=cid: app.export_thread(target, fmt="json"),
                            ),
                            ft.PopupMenuItem(
                                content="Delete thread",
                                icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                                on_click=lambda _, target=cid: app.remove_chat(target),
                            ),
                        ],
                    ),
                ],
            ),
        )

    thread_items: list[ft.Control] = []
    if pinned:
        thread_items.append(ft.Text("PINNED", size=10, weight=ft.FontWeight.W_700, color=palette.text_muted))
        thread_items.extend(_thread_tile(c) for c in pinned)
    if recent:
        thread_items.append(ft.Text("RECENT", size=10, weight=ft.FontWeight.W_700, color=palette.text_muted))
        thread_items.extend(_thread_tile(c) for c in recent)
    if not thread_items:
        thread_items.append(
            ft.Container(
                padding=14,
                content=ft.Text(
                    "No matching conversations yet. Start a prompt on the right.",
                    size=12,
                    color=palette.text_muted,
                ),
            )
        )

    ent = get_entitlement(db_path=app.db_path)
    tier_badge = "PRO" if ent.get("tier") == "pro" else "FREE"

    return ft.Container(
        width=width,
        bgcolor=palette.drawer_bg,
        border=ft.Border.only(right=ft.BorderSide(1, palette.border)),
        padding=12,
        content=ft.Column(
            spacing=10,
            expand=True,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.Icon(ft.Icons.BALANCE_ROUNDED, size=18, color=palette.accent),
                                ft.Text("Dialectic", size=15, weight=ft.FontWeight.W_700, color=palette.text_primary),
                                ft.Container(
                                    padding=ft.Padding.symmetric(horizontal=6, vertical=1),
                                    border_radius=5,
                                    bgcolor=palette.accent_soft,
                                    content=ft.Text(tier_badge, size=9.5, weight=ft.FontWeight.W_700, color=palette.accent),
                                ),
                            ],
                        ),
                        ft.IconButton(
                            icon=ft.Icons.ADD_COMMENT_OUTLINED,
                            icon_size=18,
                            icon_color=palette.text_primary,
                            tooltip="New Chat",
                            on_click=lambda _: app.start_new_chat(),
                        ),
                    ],
                ),
                make_outlined_input(
                    palette,
                    hint_text="Search chats & messages…",
                    value=app.thread_search_query,
                    on_change=app.on_thread_search_change,
                ),
                ft.Row(spacing=6, wrap=True, controls=filter_chips),
                ft.ListView(expand=True, spacing=4, controls=thread_items),
                ft.Divider(height=1, color=palette.border),
                ft.Column(
                    spacing=2,
                    tight=True,
                    controls=[
                        ft.TextButton(
                            content="Workspace Memory Vault",
                            icon=ft.Icons.PSYCHOLOGY_ALT_OUTLINED,
                            on_click=lambda _: app.open_overlay_panel("memory"),
                            style=ft.ButtonStyle(color=palette.text_secondary),
                        ),
                        ft.TextButton(
                            content="Epistemic Lab (Stats · Habits · Roadmap)",
                            icon=ft.Icons.SCIENCE_OUTLINED,
                            on_click=lambda _: app.toggle_epistemic_lab(True),
                            style=ft.ButtonStyle(color=palette.text_secondary),
                        ),
                        ft.TextButton(
                            content="Routing, Pro Billing & Privacy",
                            icon=ft.Icons.TUNE_ROUNDED,
                            on_click=lambda _: app.open_overlay_panel("settings"),
                            style=ft.ButtonStyle(color=palette.text_secondary),
                        ),
                    ],
                ),
            ],
        ),
    )


def build_memory_vault_panel(app: Any, palette: ThemePalette) -> ft.ListView:
    """Opt-in Workspace Memory inspector: inspect, add, pin, edit, or wipe episodic/semantic memories."""
    ws = get_workspace("default", db_path=app.db_path) or {"memory_opt_in": 0}
    opted_in = int(ws.get("memory_opt_in", 0)) == 1
    memories = list_memories(workspace_id="default", limit=100, db_path=app.db_path)

    mem_cards: list[ft.Control] = []
    for mem in memories:
        mid = str(mem["id"])
        pinned = int(mem.get("is_pinned", 0)) == 1
        kind = str(mem.get("kind", "episodic")).upper()
        mem_cards.append(
            ft.Container(
                padding=12,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.accent if pinned else palette.border),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        ft.Column(
                            spacing=4,
                            expand=True,
                            controls=[
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                            border_radius=5,
                                            bgcolor=palette.elevated,
                                            content=ft.Text(kind, size=10, font_family="monospace", color=palette.accent),
                                        ),
                                        ft.Text(
                                            "Pinned" if pinned else f"Polarity: {mem.get('stance_polarity', 'neutral')}",
                                            size=11,
                                            color=palette.text_muted,
                                        ),
                                    ],
                                ),
                                ft.Text(str(mem["claim_text"]), size=13, selectable=True, color=palette.text_primary),
                            ],
                        ),
                        ft.Row(
                            spacing=2,
                            controls=[
                                ft.IconButton(
                                    icon=ft.Icons.PUSH_PIN if pinned else ft.Icons.PUSH_PIN_OUTLINED,
                                    icon_size=17,
                                    icon_color=palette.accent if pinned else palette.text_muted,
                                    tooltip="Pin / unpin memory",
                                    on_click=lambda _, target=mid, p=not pinned: app.handle_pin_memory(target, p),
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                                    icon_size=17,
                                    icon_color=palette.adversary,
                                    tooltip="Delete memory",
                                    on_click=lambda _, target=mid: app.handle_delete_memory(target),
                                ),
                            ],
                        ),
                    ],
                ),
            )
        )

    if not mem_cards:
        mem_cards.append(
            ft.Container(
                padding=16,
                border_radius=10,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Text(
                    "No workspace memories stored. Enable opt-in memory above or pin an explicit architectural commitment below.",
                    size=12.5,
                    color=palette.text_muted,
                ),
            )
        )

    return ft.ListView(
        expand=True,
        padding=20,
        spacing=14,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Workspace Memory & Contradiction Vault", size=18, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(
                        content="← Back to Chat",
                        on_click=lambda _: app.close_overlay_panel(),
                        style=ft.ButtonStyle(color=palette.accent),
                    ),
                ],
            ),
            ft.Container(
                padding=14,
                border_radius=12,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Column(
                            spacing=3,
                            expand=True,
                            controls=[
                                ft.Text(
                                    "Opt-In Episodic & Semantic Memory",
                                    size=14,
                                    weight=ft.FontWeight.W_600,
                                    color=palette.text_primary,
                                ),
                                ft.Text(
                                    "When enabled, Dialectic extracts durable commitments locally in SQLite and flags contradictions across threads.",
                                    size=12,
                                    color=palette.text_secondary,
                                ),
                            ],
                        ),
                        ft.Switch(
                            value=opted_in,
                            active_color=palette.accent,
                            on_change=lambda e: app.toggle_workspace_memory(bool(e.control.value)),
                        ),
                    ],
                ),
            ),
            ft.Container(
                padding=14,
                border_radius=12,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Text("Add Explicit Commitment / Rule", size=13, weight=ft.FontWeight.W_600, color=palette.text_primary),
                        app.manual_memory_input,
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.FilledButton(
                                    content="Save Pinned Commitment",
                                    icon=ft.Icons.ADD_ROUNDED,
                                    on_click=lambda _: app.handle_add_manual_memory(),
                                ),
                                ft.OutlinedButton(
                                    content="Wipe All Memories",
                                    icon=ft.Icons.DELETE_SWEEP_OUTLINED,
                                    on_click=lambda _: app.handle_wipe_memories(),
                                ),
                            ],
                        ),
                    ],
                ),
            ),
            *mem_cards,
        ],
    )


def build_settings_and_billing_panel(app: Any, palette: ThemePalette) -> ft.ListView:
    """Routing (Proxy / OS-Keystore BYOK / LAN Ollama), Freemium & Play Billing, and Privacy/Data Deletion."""
    ent = get_entitlement(db_path=app.db_path)
    gate = evaluate_entitlement("hosted_proxy", db_path=app.db_path)
    usage = get_usage_rollup(days=7, db_path=app.db_path)

    byok_status_chips: list[ft.Control] = []
    for prov in SUPPORTED_BYOK_PROVIDERS:
        masked = mask_secret(app.keystore.get_byok_key(prov))
        byok_status_chips.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=5),
                border_radius=8,
                bgcolor=palette.elevated,
                border=ft.Border.all(1, palette.emerald if masked else palette.border),
                content=ft.Row(
                    spacing=6,
                    tight=True,
                    controls=[
                        ft.Text(
                            f"{prov.title()}: {masked or 'Not set'}",
                            size=11.5,
                            font_family="monospace",
                            color=palette.emerald if masked else palette.text_muted,
                        ),
                        ft.IconButton(
                            icon=ft.Icons.CLOSE_ROUNDED,
                            icon_size=13,
                            visible=bool(masked),
                            tooltip=f"Remove {prov.title()} key",
                            on_click=lambda _, p=prov: app.clear_byok_key(p),
                        ),
                    ],
                ),
            )
        )

    sku_cards: list[ft.Control] = []
    for sku in PLAY_SUBSCRIPTION_SKUS:
        sku_cards.append(
            ft.Container(
                padding=12,
                border_radius=10,
                bgcolor=palette.elevated,
                border=ft.Border.all(1, palette.border_strong),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Column(
                            spacing=2,
                            expand=True,
                            controls=[
                                ft.Text(f"{sku['title']} · {sku['price_display']}", size=13.5, weight=ft.FontWeight.W_700, color=palette.text_primary),
                                ft.Text(sku["benefits"], size=11.5, color=palette.text_secondary),
                            ],
                        ),
                        ft.FilledButton(
                            content="Subscribe",
                            on_click=lambda _, pid=sku["product_id"]: app.handle_play_subscribe(pid),
                        ),
                    ],
                ),
            )
        )

    return ft.ListView(
        expand=True,
        padding=20,
        spacing=16,
        controls=[
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text("Routing, Subscription & Privacy", size=18, weight=ft.FontWeight.W_700, color=palette.text_primary),
                    ft.TextButton(
                        content="← Back to Chat",
                        on_click=lambda _: app.close_overlay_panel(),
                        style=ft.ButtonStyle(color=palette.accent),
                    ),
                ],
            ),
            # 1. Multi-Provider Routing & OS Secure Storage BYOK
            ft.Container(
                padding=16,
                border_radius=12,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Text("1. Multi-Provider Routing & Secure BYOK Vault", size=14, weight=ft.FontWeight.W_700, color=palette.text_primary),
                        ft.Text(
                            "Route Priority: Hosted Proxy (keys stay off-device) · Direct BYOK (stored in OS Keystore, never SQLite) · Self-Hosted LAN Ollama · Deterministic Offline Fallback.",
                            size=12,
                            color=palette.text_secondary,
                        ),
                        ft.Row(
                            spacing=10,
                            wrap=True,
                            controls=[app.route_dropdown, app.byok_provider_dropdown],
                        ),
                        ft.Row(spacing=8, wrap=True, controls=byok_status_chips),
                        ft.Row(
                            spacing=8,
                            controls=[
                                app.byok_key_input,
                                ft.FilledButton(
                                    content="Save to OS Keystore",
                                    icon=ft.Icons.LOCK_OUTLINE_ROUNDED,
                                    on_click=lambda _: app.save_byok_key_from_ui(),
                                ),
                            ],
                        ),
                        ft.Divider(height=1, color=palette.border),
                        ft.Text("Hosted Proxy & LAN / Tailscale Ollama Endpoints", size=12.5, weight=ft.FontWeight.W_600, color=palette.text_primary),
                        app.proxy_url_input,
                        ft.Row(spacing=8, controls=[app.host_input, app.model_input]),
                        ft.Row(
                            spacing=8,
                            wrap=True,
                            controls=[
                                ft.FilledButton(
                                    content="Save Endpoints",
                                    icon=ft.Icons.SAVE_OUTLINED,
                                    on_click=lambda _: app.save_ollama_settings(),
                                ),
                                ft.OutlinedButton(
                                    content="Ping LAN Ollama",
                                    icon=ft.Icons.NETWORK_CHECK_ROUNDED,
                                    on_click=lambda _: app.check_ollama_ping(),
                                ),
                                ft.OutlinedButton(
                                    content=f"Live Push-to-Talk Flag: {'ON' if app.live_ptt_enabled else 'OFF'}",
                                    icon=ft.Icons.GRAPHIC_EQ_ROUNDED,
                                    on_click=lambda _: app.toggle_live_ptt_flag(),
                                ),
                            ],
                        ),
                        ft.Text(app.ollama_status_message, size=11.5, color=palette.text_muted),
                    ],
                ),
            ),
            # 2. Freemium Quotas, Telemetry & Google Play Billing
            ft.Container(
                padding=16,
                border_radius=12,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text("2. Plan & Local Telemetry Ledger", size=14, weight=ft.FontWeight.W_700, color=palette.text_primary),
                                ft.Container(
                                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                    border_radius=6,
                                    bgcolor=palette.accent_soft,
                                    content=ft.Text(
                                        f"Active Tier: {str(ent.get('tier', 'free')).upper()}",
                                        size=11,
                                        weight=ft.FontWeight.W_700,
                                        color=palette.accent,
                                    ),
                                ),
                            ],
                        ),
                        ft.Text(
                            f"Hosted Proxy Today: {gate.used_today}/{gate.daily_limit} messages · "
                            f"7-Day Requests: {usage['total_requests']} · Tokens: {usage['total_tokens']} · "
                            f"Mean Latency: {usage['avg_latency_ms']} ms",
                            size=12,
                            font_family="monospace",
                            color=palette.text_secondary,
                        ),
                        *sku_cards,
                    ],
                ),
            ),
            # 3. Play Store Policy, Privacy, Export & Full Account/Data Wipe
            ft.Container(
                padding=16,
                border_radius=12,
                bgcolor=palette.surface,
                border=ft.Border.all(1, palette.border),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Text("3. Privacy, Legal & Data Portability (Google Play Compliant)", size=14, weight=ft.FontWeight.W_700, color=palette.text_primary),
                        ft.Text(
                            "Non-Clinical Disclaimer: Dialectic OS is an epistemic reasoning and engineering assistant. "
                            "It does not diagnose, treat, or advise on medical or psychiatric conditions.",
                            size=12,
                            color=palette.text_secondary,
                        ),
                        ft.Row(
                            spacing=10,
                            wrap=True,
                            controls=[
                                ft.OutlinedButton(
                                    content="Privacy Policy",
                                    icon=ft.Icons.PRIVACY_TIP_OUTLINED,
                                    on_click=lambda _: app.open_external_link(PRIVACY_POLICY_URL),
                                ),
                                ft.OutlinedButton(
                                    content="Terms of Service",
                                    icon=ft.Icons.DESCRIPTION_OUTLINED,
                                    on_click=lambda _: app.open_external_link(TERMS_OF_SERVICE_URL),
                                ),
                                ft.OutlinedButton(
                                    content="Web Account Deletion Info",
                                    icon=ft.Icons.PERSON_REMOVE_OUTLINED,
                                    on_click=lambda _: app.open_external_link(ACCOUNT_DELETION_URL),
                                ),
                            ],
                        ),
                        ft.Row(
                            spacing=10,
                            wrap=True,
                            controls=[
                                ft.FilledButton(
                                    content="Export All Data (.zip)",
                                    icon=ft.Icons.ARCHIVE_OUTLINED,
                                    on_click=lambda _: app.handle_export_full_zip(),
                                ),
                                ft.OutlinedButton(
                                    content="Delete Account & Wipe All Local Data",
                                    icon=ft.Icons.WARNING_AMBER_ROUNDED,
                                    on_click=lambda _: app.handle_wipe_all_data(),
                                ),
                            ],
                        ),
                    ],
                ),
            ),
        ],
    )
