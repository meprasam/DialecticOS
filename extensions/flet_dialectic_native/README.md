# Dialectic Native Flet Extension (`flet_dialectic_native`)

Thin Flutter/Python Flet Service extension wrapping:
1. **Google Play Billing Library 8.0+** via `in_app_purchase: ^3.2.0` (`in_app_purchase_android` merges `com.android.vending.BILLING` and Billing v8 metadata automatically—never declare legacy AIDL billing manually in `pyproject.toml`).
2. **Native OS Speech-to-Text** via `speech_to_text: ^7.0.0` for low-latency on-device voice dictation.

## Integration in Play Track Builds
1. Add `flet-secure-storage` and `./extensions/flet_dialectic_native` to `dependencies` in `pyproject.toml` when building the signed Play Console Internal/Closed Testing `.aab`.
2. Pass the extension's `PlayBillingNativeBridge` instance to `PlayBillingService(native_bridge=...)` in `main.py` and verify purchase tokens server-side against `POST /v1/billing/verify-play` (`proxy/app.py`).
