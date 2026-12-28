"""Freemium entitlement gate and Google Play Billing v8 abstraction layer.

Monetization rules:
- Free tier:
  - Up to `FREE_DAILY_HOSTED_LIMIT` (15) hosted-proxy messages per UTC day.
  - Unlimited local/LAN Ollama, offline fallback, and user-supplied BYOK turns.
  - Local text/Markdown file attachments included; hosted cloud vision/PDF analysis requires Pro.
- Pro subscription (`dialectic_pro_monthly`, `dialectic_pro_yearly`):
  - Higher daily hosted quota (500/day), priority model routing, hosted vision & PDF analysis.
- Google Play compliance:
  - On Android Play builds, digital upgrades route strictly through Google Play Billing Library 8.0+
    via `PlayBillingService` (no external web checkout links rendered on Android).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from core.db import DEFAULT_DB_PATH, count_daily_usage, get_entitlement, upsert_entitlement

FREE_DAILY_HOSTED_LIMIT = 15
PRO_DAILY_HOSTED_LIMIT = 500

PLAY_SUBSCRIPTION_SKUS: tuple[dict[str, str], ...] = (
    {
        "product_id": "dialectic_pro_monthly",
        "title": "Dialectic Pro (Monthly)",
        "price_display": "$7.99 / month",
        "benefits": "500 hosted critiques/day · Vision & PDF analysis · Priority reasoning models",
    },
    {
        "product_id": "dialectic_pro_yearly",
        "title": "Dialectic Pro (Annual)",
        "price_display": "$69.99 / year",
        "benefits": "Save 27% · 500 hosted critiques/day · Vision & PDF analysis · Priority routing",
    },
)


@dataclass(frozen=True)
class EntitlementDecision:
    """Result of checking whether a chat request is permitted under the active tier."""

    allowed: bool
    tier: str
    route: str
    used_today: int
    daily_limit: int | None
    remaining_today: int | None
    error_code: str = ""
    reason: str = ""
    upgrade_recommended: bool = False


class BillingProvider(Protocol):
    """Platform-agnostic billing interface (Google Play Billing on Android, Mock/Verify in tests)."""

    def list_products(self) -> list[dict[str, str]]: ...

    def purchase_subscription(
        self,
        product_id: str,
        *,
        db_path: str | Path = DEFAULT_DB_PATH,
    ) -> dict[str, Any]: ...

    def restore_purchases(self, *, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any]: ...


def evaluate_entitlement(
    route: str,
    *,
    has_hosted_vision_or_pdf: bool = False,
    day_utc: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> EntitlementDecision:
    """Check daily quotas and feature gates for `route` without network calls."""
    ent = get_entitlement(db_path=db_path)
    tier = str(ent.get("tier", "free"))
    status = str(ent.get("status", "active"))

    # Check expiration timestamp if set.
    expires_at = ent.get("expires_at")
    if tier == "pro" and expires_at:
        try:
            exp_dt = datetime.fromisoformat(str(expires_at))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if exp_dt < datetime.now(timezone.utc) and status != "grace_period":
                ent = upsert_entitlement(tier="free", status="expired", source=str(ent.get("source", "local_default")), db_path=db_path)
                tier = "free"
        except ValueError:
            pass

    is_active_pro = tier == "pro" and status in ("active", "grace_period")

    # Local Ollama, Offline Fallback, and user's own BYOK keys are NEVER artificially paywalled.
    if route in ("byok", "ollama_lan", "offline_fallback"):
        used = count_daily_usage(route=route, day_utc=day_utc, db_path=db_path)
        return EntitlementDecision(
            allowed=True,
            tier="pro" if is_active_pro else "free",
            route=route,
            used_today=used,
            daily_limit=None,
            remaining_today=None,
        )

    # Hosted proxy route: enforce Free vs Pro daily message cap and multimodal attachment gate.
    limit = int(ent.get("daily_hosted_limit") or (PRO_DAILY_HOSTED_LIMIT if is_active_pro else FREE_DAILY_HOSTED_LIMIT))
    used = count_daily_usage(route="hosted_proxy", day_utc=day_utc, db_path=db_path)
    remaining = max(0, limit - used)

    if has_hosted_vision_or_pdf and not is_active_pro and int(ent.get("attachments_vision_enabled", 0)) != 1:
        return EntitlementDecision(
            allowed=False,
            tier="free",
            route=route,
            used_today=used,
            daily_limit=limit,
            remaining_today=remaining,
            error_code="PRO_VISION_REQUIRED",
            reason="Hosted image & PDF multimodal analysis requires Dialectic Pro (or use your own BYOK key for free).",
            upgrade_recommended=True,
        )

    if used >= limit:
        return EntitlementDecision(
            allowed=False,
            tier="pro" if is_active_pro else "free",
            route=route,
            used_today=used,
            daily_limit=limit,
            remaining_today=0,
            error_code="QUOTA_EXCEEDED",
            reason=(
                f"Daily hosted quota reached ({used}/{limit} messages today). "
                "Switch to BYOK / LAN Ollama for unlimited free turns or upgrade to Dialectic Pro."
            ),
            upgrade_recommended=not is_active_pro,
        )

    return EntitlementDecision(
        allowed=True,
        tier="pro" if is_active_pro else "free",
        route=route,
        used_today=used,
        daily_limit=limit,
        remaining_today=remaining,
    )


class PlayBillingService:
    """Google Play Billing v8 client coordinator with server-side proxy receipt verification hook."""

    def __init__(self, native_bridge: Any | None = None, proxy_verify_fn: Any | None = None) -> None:
        self._native_bridge = native_bridge
        self._proxy_verify_fn = proxy_verify_fn

    def list_products(self) -> list[dict[str, str]]:
        return [dict(item) for item in PLAY_SUBSCRIPTION_SKUS]

    def apply_verified_play_receipt(
        self,
        *,
        product_id: str,
        signed_jwt: str,
        expires_at: str | None = None,
        db_path: str | Path = DEFAULT_DB_PATH,
    ) -> dict[str, Any]:
        """Persist a proxy-verified Google Play subscription entitlement locally."""
        resolved_expiry = expires_at or (
            datetime.now(timezone.utc) + timedelta(days=365 if "yearly" in product_id else 31)
        ).isoformat()
        return upsert_entitlement(
            tier="pro",
            status="active",
            source="google_play",
            product_id=product_id,
            daily_hosted_limit=PRO_DAILY_HOSTED_LIMIT,
            attachments_vision_enabled=True,
            priority_routing_enabled=True,
            expires_at=resolved_expiry,
            signed_entitlement_jwt=signed_jwt,
            db_path=db_path,
        )

    def purchase_subscription(
        self,
        product_id: str,
        *,
        db_path: str | Path = DEFAULT_DB_PATH,
    ) -> dict[str, Any]:
        """Trigger Google Play purchase sheet when running inside a signed Play track build."""
        valid_ids = {p["product_id"] for p in PLAY_SUBSCRIPTION_SKUS}
        if product_id not in valid_ids:
            raise ValueError(f"Unknown subscription SKU: {product_id!r}")

        if self._native_bridge is None:
            return {
                "ok": False,
                "status": "play_store_build_required",
                "message": (
                    "Google Play Billing purchases activate when installed from a signed Google Play "
                    "Internal/Closed test track. BYOK and LAN Ollama remain 100% free on all platforms."
                ),
            }

        token = self._native_bridge.launch_billing_flow(product_id)
        if self._proxy_verify_fn is not None:
            verified = self._proxy_verify_fn(product_id=product_id, purchase_token=token)
            ent = self.apply_verified_play_receipt(
                product_id=product_id,
                signed_jwt=str(verified.get("entitlement_jwt", "")),
                expires_at=verified.get("expires_at"),
                db_path=db_path,
            )
            return {"ok": True, "status": "active", "entitlement": ent}
        return {"ok": False, "status": "verification_unavailable", "message": "Hosted billing verifier unreachable."}

    def restore_purchases(self, *, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any]:
        if self._native_bridge is None:
            return {"ok": False, "status": "no_native_store", "entitlement": get_entitlement(db_path=db_path)}
        restored = self._native_bridge.query_active_purchases()
        if not restored:
            return {"ok": True, "status": "none_found", "entitlement": get_entitlement(db_path=db_path)}
        latest = restored[0]
        if self._proxy_verify_fn is not None:
            verified = self._proxy_verify_fn(
                product_id=latest["product_id"],
                purchase_token=latest["purchase_token"],
            )
            ent = self.apply_verified_play_receipt(
                product_id=latest["product_id"],
                signed_jwt=str(verified.get("entitlement_jwt", "")),
                expires_at=verified.get("expires_at"),
                db_path=db_path,
            )
            return {"ok": True, "status": "restored", "entitlement": ent}
        return {"ok": False, "status": "verification_unavailable", "entitlement": get_entitlement(db_path=db_path)}
