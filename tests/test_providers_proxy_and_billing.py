"""Tests for multi-provider SSE router, FastAPI hosted proxy, OS keystore isolation, Play Billing quotas, and API 36 manifest rules."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
import tomllib

import httpx

from core.billing import FREE_DAILY_HOSTED_LIMIT, PlayBillingService, evaluate_entitlement
from core.db import get_connection, init_db, record_usage_ledger
from core.providers import ChatTurnRequest, ProviderRouter
from core.secrets import DesktopKeyringOrScopedFileBackend, InMemorySecretBackend, SecureKeyStore, mask_secret, redact_secrets
from proxy.app import QUOTA_STORE, app as proxy_fastapi_app


def test_secure_keystore_isolation_and_secret_redaction(tmp_path: Path) -> None:
    db_file = tmp_path / "no_secrets.db"
    init_db(db_path=db_file, seed=False)

    vault_backend = DesktopKeyringOrScopedFileBackend(fallback_dir=tmp_path / "os_vault")
    store = SecureKeyStore(backend=vault_backend)
    fake_key = "sk-testOnlySyntheticKey998877665544"
    store.set_byok_key("openai", fake_key)

    assert store.get_byok_key("openai") == fake_key
    assert mask_secret(fake_key) == "sk-••••5544"
    assert "[REDACTED_SECRET]" in redact_secrets(f"Authorization: Bearer {fake_key}")

    # Verify the key NEVER appears anywhere in the SQLite database file
    raw_db_bytes = db_file.read_bytes()
    assert fake_key.encode("utf-8") not in raw_db_bytes
    with get_connection(db_file) as conn:
        settings_rows = conn.execute("SELECT * FROM app_settings").fetchall()
        assert all(fake_key not in str(dict(r)) for r in settings_rows)

    store.wipe_all_secrets()
    assert store.get_byok_key("openai") is None


def test_fastapi_sse_proxy_streaming_play_billing_and_account_delete(tmp_path: Path) -> None:
    db_file = tmp_path / "proxy_router.db"
    init_db(db_path=db_file, seed=False)
    QUOTA_STORE.daily_counts.clear()
    QUOTA_STORE.minute_hits.clear()
    QUOTA_STORE.pro_subjects.clear()

    keystore = SecureKeyStore(backend=InMemorySecretBackend())
    keystore.set_proxy_token("device_test_jwt_token_001")
    asgi_transport = httpx.ASGITransport(app=proxy_fastapi_app)

    router = ProviderRouter(keystore=keystore, db_path=db_file, transport=asgi_transport)

    async def _exercise_proxy() -> None:
        async with httpx.AsyncClient(transport=asgi_transport, base_url="http://proxy.local") as client:
            health = await client.get("/v1/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

        # Stream a full Adversary turn over real HTTP/SSE through FastAPI proxy -> ProviderRouter
        req = ChatTurnRequest(
            request_id="req_sse_001",
            user_prompt="We should skip backups and tests to launch two days earlier.",
            mode="adversary",
            route_preference="hosted_proxy",
            proxy_url="http://proxy.local",
            include_audit=True,
        )
        events = [ev async for ev in router.stream_turn(req)]
        event_names = [e.event for e in events]
        assert "meta" in event_names
        assert "delta" in event_names
        assert "audit" in event_names
        assert "usage" in event_names
        assert event_names[-1] == "done"

        # Verify Google Play purchaseToken verification upgrades account & unlocks Pro entitlement
        async with httpx.AsyncClient(transport=asgi_transport, base_url="http://proxy.local") as client:
            verify_resp = await client.post(
                "/v1/billing/verify-play",
                headers={"Authorization": "Bearer device_test_jwt_token_001"},
                json={
                    "product_id": "dialectic_pro_monthly",
                    "purchase_token": "play_token_valid_synthetic_12345",
                    "package_name": "org.dialecticos",
                },
            )
            assert verify_resp.status_code == 200
            verified_body = verify_resp.json()
            assert verified_body["verified"] is True
            assert verified_body["tier"] == "pro"

            billing_svc = PlayBillingService()
            ent = billing_svc.apply_verified_play_receipt(
                product_id="dialectic_pro_monthly",
                signed_jwt=verified_body["entitlement_jwt"],
                expires_at=verified_body["expires_at"],
                db_path=db_file,
            )
            assert ent["tier"] == "pro"
            assert ent["daily_hosted_limit"] == 500

            del_resp = await client.delete(
                "/v1/account",
                headers={"Authorization": "Bearer device_test_jwt_token_001"},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["deleted"] is True

    asyncio.run(_exercise_proxy())


def test_freemium_quota_enforcement_backoff_cancellation_and_safety_gate(tmp_path: Path) -> None:
    db_file = tmp_path / "quotas.db"
    init_db(db_path=db_file, seed=False)
    keystore = SecureKeyStore(backend=InMemorySecretBackend())

    # Exhaust Free daily hosted proxy limit (15 messages)
    for idx in range(FREE_DAILY_HOSTED_LIMIT):
        record_usage_ledger(
            route="hosted_proxy",
            provider="dialectic_hosted",
            model_id="dialectic-hosted-v2",
            prompt_tokens=20,
            completion_tokens=40,
            db_path=db_file,
        )

    blocked_hosted = evaluate_entitlement("hosted_proxy", db_path=db_file)
    assert blocked_hosted.allowed is False
    assert blocked_hosted.error_code == "QUOTA_EXCEEDED"

    # BYOK and LAN Ollama remain 100% allowed and un-paywalled even when hosted Free quota is 0!
    assert evaluate_entitlement("byok", db_path=db_file).allowed is True
    assert evaluate_entitlement("ollama_lan", db_path=db_file).allowed is True

    # Verify HTTP 429 retry-with-backoff recovery on BYOK
    keystore.set_byok_key("openai", "sk-syntheticRetryTestKey1234567890")
    attempts = 0

    async def _mock_byok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
        sse_body = (
            'data: {"choices":[{"delta":{"content":"Recovered after 429 backoff."}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=sse_body)

    router = ProviderRouter(
        keystore=keystore,
        db_path=db_file,
        transport=httpx.MockTransport(_mock_byok_handler),
        base_backoff_s=0.01,
    )

    async def _run_retry_and_safety() -> None:
        req = ChatTurnRequest(
            request_id="req_retry_1",
            user_prompt="Test 429 backoff retry",
            mode="standard",
            route_preference="byok",
            byok_provider="openai",
        )
        evs = [e async for e in router.stream_turn(req)]
        assert attempts == 2
        text = "".join(e.data.get("text", "") for e in evs if e.event == "delta")
        assert "Recovered after 429 backoff." in text

        # Non-clinical boundary intercepts diagnosis requests before hitting external APIs
        clinical_req = ChatTurnRequest(
            request_id="req_clinical_1",
            user_prompt="Please give me a psychiatric diagnosis and prescribe me medication dosage.",
            mode="adversary",
            route_preference="byok",
            byok_provider="openai",
        )
        c_evs = [e async for e in router.stream_turn(clinical_req)]
        c_text = "".join(e.data.get("text", "") for e in c_evs if e.event == "delta")
        assert "Non-Clinical Boundary" in c_text
        assert not any(e.event == "audit" for e in c_evs)

        # Mid-stream stop-generation cancellation
        cancel_ev = asyncio.Event()
        cancel_ev.set()
        stop_req = ChatTurnRequest(
            request_id="req_stop_1",
            user_prompt="Cancel immediately",
            mode="adversary",
            route_preference="offline_fallback",
        )
        s_evs = [e async for e in router.stream_turn(stop_req, cancel_event=cancel_ev)]
        assert s_evs[-1].data.get("finish_reason") == "cancelled"

    asyncio.run(_run_retry_and_safety())


def test_play_store_api36_manifest_permissions_and_zero_bundled_secrets() -> None:
    root = Path(__file__).resolve().parent.parent
    pyproject_data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))

    flet_cfg = pyproject_data["tool"]["flet"]
    android_cfg = flet_cfg["android"]
    perms = android_cfg["permission"]
    manifest_app = android_cfg["manifest_application"]
    excludes = set(flet_cfg["app"]["exclude"])

    # Verify strict Play Store security & packaging flags
    assert android_cfg["legacy_packaging"] is False  # 16 KB page alignment
    assert android_cfg["proguard_default_rules"] is True
    assert manifest_app["allowBackup"] == "false"
    assert manifest_app["usesCleartextTraffic"] == "false"
    assert perms["android.permission.READ_MEDIA_IMAGES"] is False
    assert perms["android.permission.ACCESS_FINE_LOCATION"] is False
    assert {"*.db", ".env", "proxy", "tests"} <= excludes

    # Verify zero real secret prefixes exist across core/, ui/, proxy/, and main.py
    real_secret_re = re.compile(r"(sk-proj-[A-Za-z0-9]{20,}|AIzaSy[A-Za-z0-9_-]{25,})")
    for py_file in [*root.glob("main.py"), *root.glob("core/**/*.py"), *root.glob("ui/**/*.py"), *root.glob("proxy/**/*.py")]:
        content = py_file.read_text(encoding="utf-8")
        assert not real_secret_re.search(content), f"Potential hardcoded secret in {py_file}"
