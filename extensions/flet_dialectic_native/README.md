# Dialectic Native Flet Extension (`flet_dialectic_native`)

Complete Flet 1.2+ Python + Flutter service extension wrapping:
1. **Google Play Billing Library 8.0+** via `in_app_purchase: ^3.2.0` (`in_app_purchase_android` merges `com.android.vending.BILLING` and Play Billing v8 metadata automatically—never declare legacy AIDL billing manually in `pyproject.toml`).
2. **Native OS Speech-to-Text** via `speech_to_text: ^7.0.0` for low-latency on-device voice dictation.

## Files Included
- `pyproject.toml` — Python build manifest (`flet-dialectic-native`).
- `src/flet_dialectic_native/__init__.py` — `DialecticNativeService` Flet `ft.Service` control (`launch_billing_flow`, `restore_purchases`, `listen_once`).
- `src/flutter/flet_dialectic_native/pubspec.yaml` — Flutter companion plugin dependencies (`in_app_purchase`, `speech_to_text`).
- `src/flutter/flet_dialectic_native/lib/flet_dialectic_native.dart` — Dart `FletExtension` & `FletService` implementation handling Play Store purchase streams, purchase acknowledgment, restoration, and voice dictation.

## Enabling in Production Play Store `.aab` Builds
1. Add `flet-secure-storage` and `./extensions/flet_dialectic_native` to `dependencies` in the root `pyproject.toml` when compiling the signed Play Console `.aab`.
2. Register `DialecticNativeService()` in `page.services` inside `main.py` and pass it as `native_bridge` to `PlayBillingService(native_bridge=...)`, verifying `purchase_token` server-side against `POST /v1/billing/verify-play` (`proxy/app.py`).
