"""Python Flet Service client for Google Play Billing v8.0+ & OS Speech-to-Text.

Connects `PlayBillingService(native_bridge=...)` in `core/billing.py` and the
composer microphone button in `main.py` to the companion Flutter plugin in
`src/flutter/flet_dialectic_native`.
"""

from __future__ import annotations

from typing import Any

import flet as ft


@ft.control("DialecticNativeService")
class DialecticNativeService(ft.Service):
    """Flet 1.2+ Service bridging Google Play Billing & Speech-to-Text."""

    async def launch_billing_flow(self, product_id: str) -> dict[str, Any]:
        """Launch Google Play Billing sheet for `dialectic_pro_monthly` or `dialectic_pro_yearly`."""
        result = await self._invoke_method(
            "launch_billing_flow",
            {"product_id": product_id},
            timeout=120,
        )
        return dict(result or {})

    async def restore_purchases(self) -> list[dict[str, Any]]:
        """Query active Google Play subscriptions for account restoration."""
        result = await self._invoke_method("restore_purchases", {}, timeout=30)
        return list(result or [])

    async def listen_once(self, locale_id: str = "en_US") -> dict[str, Any]:
        """Capture a single utterance from native OS Speech-to-Text."""
        result = await self._invoke_method(
            "listen_once",
            {"locale_id": locale_id},
            timeout=30,
        )
        return dict(result or {})
