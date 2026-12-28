# Google Play Store Release & Security Checklist (Android 16 / API Level 36)

This guide covers building, signing, verifying, and submitting **Dialectic (`org.dialecticos`) v2.0** to Google Play Console in compliance with Google Play's **Android 16 (API 36)**, **16 KB page-size**, **Generative AI**, and **Data Safety** policies.

---

## 1. Generate Your Upload Keystore (Keep Outside Git!)

```bash
keytool -genkey -v \
  -keystore ~/dialectic-upload-keystore.jks \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -alias upload
chmod 600 ~/dialectic-upload-keystore.jks
```

Never store keystore files (`*.jks`) or passwords in `pyproject.toml` or Git.

---

## 2. Build the Signed Release `.aab` (API 36 + 16 KB Page-Aligned)

Flet 1.2.1+ (powered by Flutter 3.50+) targets **`compileSdkVersion = 36`** and **`targetSdkVersion = 36`** (`minSdkVersion = 24`) with modern uncompressed 16 KB page-aligned native libraries (`legacy_packaging = false`).

```bash
export FLET_ANDROID_SIGNING_KEY_STORE="$HOME/dialectic-upload-keystore.jks"
export FLET_ANDROID_SIGNING_KEY_ALIAS="upload"
read -s -p "Keystore Password: " FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD && echo
export FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD
export FLET_ANDROID_SIGNING_KEY_PASSWORD="$FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD"

flet build aab --no-rich-output
```

### Pre-Upload Verification Commands
```bash
# 1. Confirm targetSdkVersion == 36
bundletool dump manifest \
  --bundle build/aab/app-release.aab \
  --xpath /manifest/uses-sdk/@android:targetSdkVersion

# 2. Confirm zero leaked secrets or .db files inside the bundle
unzip -l build/aab/app-release.aab | grep -E "\.db|\.env|\.jks" && echo "FAIL" || echo "CLEAN"

# 3. Confirm broad media & location permissions are absent
bundletool dump manifest --bundle build/aab/app-release.aab | grep -E "READ_MEDIA_|ACCESS_FINE_LOCATION" && echo "FAIL" || echo "CLEAN"
```

---

## 3. Deploy the Hosted FastAPI SSE Proxy (`proxy/`)

Deploying `proxy/app.py` keeps upstream LLM keys (`GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) completely off user devices:

```bash
docker build -f proxy/Dockerfile -t dialectic-proxy:2.0 .
docker run -p 8080:8080 \
  -e GEMINI_API_KEY="$GEMINI_API_KEY" \
  -e DIALECTIC_ENTITLEMENT_SECRET="$(openssl rand -hex 32)" \
  dialectic-proxy:2.0
```

Set `HOSTED_PROXY_URL` to your HTTPS proxy endpoint in `Settings -> Routing`.

---

## 4. Play Console Declarations Summary

1. **App Category:** Productivity / Tools (Explicitly **not** Medical or Health & Fitness).
2. **Generative AI Policy Compliance:**
   - Every assistant turn includes a 1-tap **Flag / Report AI Output** button (`flag_message` in `core/db.py`).
   - Onboarding and composer display an explicit **AI error & Non-Clinical disclaimer**.
   - Pre-generation guardrail (`check_non_clinical_safety_boundary` in `core/adversary.py`) refuses medical/psychiatric diagnosis requests and displays 988/international crisis helplines if self-harm phrases appear.
3. **Permissions Rationale:**
   - `INTERNET` & `ACCESS_NETWORK_STATE`: Hosted proxy / BYOK / LAN Ollama inference.
   - `RECORD_AUDIO`: Optional user-initiated voice-to-text mic button only.
   - Image/PDF attachments use Android's system Storage Access Framework (`FilePicker`) requiring **zero** `READ_MEDIA_*` permissions.
4. **Data Safety & Account Deletion:**
   - Local chats & memories live in app-private SQLite (`allowBackup="false"`).
   - BYOK keys live strictly in Android Keystore via OS secure storage and are never transmitted to Dialectic servers.
   - Users can export all data (`Export All Data (.zip)`) or permanently wipe local + server state (`Delete Account & Wipe All Local Data` + `DELETE /v1/account`).
5. **Closed Testing Track:**
   - Enroll in Play App Signing, create subscriptions `dialectic_pro_monthly` and `dialectic_pro_yearly`, upload `app-release.aab` to **Closed Testing**, add your license testers, and complete the 14-day closed test before applying for Production access.
