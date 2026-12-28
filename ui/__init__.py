"""UI package for Dialectic OS v2 conversation-first client."""

from ui.markdown_blocks import (
    build_collapsible_audit_drawer,
    render_rich_message_body,
    split_markdown_and_code_blocks,
)
from ui.theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    MODE_BADGE_META,
    STARTER_PROMPTS,
    ThemePalette,
    make_outlined_input,
    resolve_palette,
)

__all__ = [
    "DARK_PALETTE",
    "LIGHT_PALETTE",
    "MODE_BADGE_META",
    "STARTER_PROMPTS",
    "ThemePalette",
    "build_collapsible_audit_drawer",
    "make_outlined_input",
    "render_rich_message_body",
    "resolve_palette",
    "split_markdown_and_code_blocks",
]
