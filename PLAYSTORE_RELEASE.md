# Google Play Store End-to-End Launch Guide — Dialectic (`org.dialecticos`) v2.0

This runbook walks you step-by-step from a fresh Ubuntu machine to a live **Google Play Store Production release** compliant with **Android 16 (API Level 36)**, **16 KB native memory page alignment**, **Google Play Billing Library v8.0+**, **Generative AI reporting**, and **Data Safety / Account Deletion** policies.

---

## Step 1 — Prerequisites on Your Build Machine (Ubuntu 22.04 / 24.04)

1. **Google Play Developer Account** (\$25 one-time registration at `https://play.google.com/console`, identity verification completed).
2. **Java 17+ (`keytool`) & Android SDK Command-Line Tools / Flutter 3.50+**:
   ```bash
   sudo apt-get update && sudo apt-get install -y openjdk-17-jdk unzip zip curl
   ```
   *(When you run `flet build aab` for the first time, Flet CLI automatically bootstraps the compatible Flutter 3.50+ / Android SDK API 36 build toolchain if not already installed.)*
3. **Install Project Dependencies & Run Pre-Flight Audit**:
   ```bash
   cd ~/dialectic-os
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt flet-cli flet-web fastapi pytest

   # Run all unit tests + Play Store pre-flight security audit
   pytest -q
   python scripts/verify_play_release.py
   ```

---

## Step 2 — Publish Mandatory Legal Pages (Free via GitHub Pages)

Google Play Console **blocks** submission unless you provide two live `https://` URLs:
1. **Privacy Policy URL** — edit `[replace-with-support-email@yourdomain.com]` in [`docs/PRIVACY_POLICY_TEMPLATE.md`](docs/PRIVACY_POLICY_TEMPLATE.md).
2. **Account & Data Deletion URL** — edit your support email in [`docs/ACCOUNT_DELETION_TEMPLATE.md`](docs/ACCOUNT_DELETION_TEMPLATE.md).

**Quick Hosting Option:** Push `docs/` to a public `dialectic-legal` GitHub repository -> **Settings -> Pages -> Deploy from `/docs`**, giving you instant `https://<username>.github.io/dialectic-legal/PRIVACY_POLICY_TEMPLATE` and `.../ACCOUNT_DELETION_TEMPLATE` URLs. Then paste those URLs into `PRIVACY_POLICY_URL` and `TERMS_URL` in `ui/panels.py` (or keep your custom domain).

---

## Step 3 — Deploy the Hosted FastAPI SSE Proxy (`proxy/`)

Deploying [`proxy/app.py`](proxy/app.py) keeps your upstream provider keys (`GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) 100% off user devices.

```bash
# Build container from repository root
docker build -f proxy/Dockerfile -t dialectic-proxy:2.0 .

# Run locally or deploy to Google Cloud Run / Fly.io / Render / VPS over HTTPS
docker run -d -p 8080:8080 \
  -e GEMINI_API_KEY="$GEMINI_API_KEY" \
  -e DIALECTIC_ENTITLEMENT_SECRET="$(openssl rand -hex 32)" \
  dialectic-proxy:2.0
```

> **Production Note:** `proxy/app.py` ships with an in-process dictionary for daily device quotas and account deletions so offline testing requires zero external services. Before scaling beyond a single container instance on Cloud Run, back `_DAILY_USAGE` and `_DELETED_DEVICES` with Redis / Firestore and connect Google Play Developer API `purchases.subscriptionsv2.get` inside `/v1/billing/verify-play`.

---

## Step 4 — Enable Native Keystore, Play Billing v8 & Speech-to-Text for Mobile Build

For the Play Store `.aab` build, add OS Keystore storage and the included native Flet service extension ([`extensions/flet_dialectic_native/`](extensions/flet_dialectic_native/README.md)) to `dependencies` in [`pyproject.toml`](pyproject.toml):

```toml
dependencies = [
    "flet>=1.2.1",
    "pydantic>=2.10,<3.0",
    "httpx>=0.28.0",
    "flet-secure-storage>=0.1.0",
    "./extensions/flet_dialectic_native",
]
```

*(Note: `in_app_purchase_android` inside `flet_dialectic_native` automatically merges `com.android.vending.BILLING` and Billing v8.0 metadata—never add legacy AIDL billing permissions manually.)*

---

## Step 5 — Generate Your Upload Keystore (Keep Outside Git!)

```bash
keytool -genkey -v \
  -keystore ~/dialectic-upload-keystore.jks \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -alias upload
chmod 600 ~/dialectic-upload-keystore.jks
```

Back up `~/dialectic-upload-keystore.jks` and its password in an encrypted password manager. Never commit `*.jks` into Git.

---

## Step 6 — Build & Verify the Signed Release `.aab` (Android 16 / API 36)

```bash
export FLET_ANDROID_SIGNING_KEY_STORE="$HOME/dialectic-upload-keystore.jks"
export FLET_ANDROID_SIGNING_KEY_ALIAS="upload"
read -s -p "Keystore Password: " FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD && echo
export FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD
export FLET_ANDROID_SIGNING_KEY_PASSWORD="$FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD"

# Increment build_number in pyproject.toml on every new upload!
flet build aab --no-rich-output
```

### Mandatory Pre-Upload Verification Commands
```bash
# 1. Run automated pre-flight + AAB bundle leak audit
python scripts/verify_play_release.py --aab build/aab/app-release.aab

# 2. Confirm targetSdkVersion == 36 (Android 16 Play Store requirement)
bundletool dump manifest \
  --bundle build/aab/app-release.aab \
  --xpath /manifest/uses-sdk/@android:targetSdkVersion
# Expected output: 36

# 3. Confirm broad media & location permissions are absent
bundletool dump manifest --bundle build/aab/app-release.aab \
  | grep -E "READ_MEDIA_|ACCESS_FINE_LOCATION|ACCESS_COARSE_LOCATION" \
  && echo "FAIL" || echo "CLEAN"
```

---

## Step 7 — Exact Google Play Console Setup & Questionnaire Answers

Create a new app in **Google Play Console** (`App name: Dialectic`, `Default language: English (US)`, `App or game: App`, `Free or paid: Free`) and complete **Policy -> App content** using these exact mappings:

1. **App Category & Store Listing:**
   - Category: **Productivity** (or **Tools**). **Never** select *Medical* or *Health & Fitness*.
   - Upload [`assets/icon.png`](assets/icon.png) (512x512), [`assets/feature_graphic.png`](assets/feature_graphic.png) (1024x500), and 4–8 phone screenshots + 1 tablet screenshot captured from `python main.py --web`.
2. **Privacy Policy:** Paste your live HTTPS URL from Step 2.
3. **App Access:** Select *"All or some functionality is restricted"* ONLY if your Hosted Proxy requires login; otherwise select *"All functionality is available without special access"* (since Offline Fallback + Free Hosted tier work out of the box with zero login wall).
4. **Ads:** Select *"No, my app does not contain ads"*.
5. **Content Rating (IARC Questionnaire):**
   - Utility / Productivity / Communication tool with AI-generated text; no violence, sexuality, gambling, or user-to-user public social feed.
6. **Target Audience & Content:**
   - Target age group: **18 and over** (or **13–15, 16–17, 18+**). Explicitly select **No** for *"Appeal to children"* (avoids Families Policy restrictions).
7. **Generative AI Policy Compliance (Already Built In):**
   - Every assistant turn renders a 1-tap **Flag / Report AI Output** action (`flag_message` in [`core/db.py`](core/db.py)) that hides reported replies immediately.
   - Onboarding and the composer footer display an explicit **AI error & Non-Clinical disclaimer**.
   - Pre-generation safety guardrail (`check_non_clinical_safety_boundary` in [`core/adversary.py`](core/adversary.py)) refuses medical/psychiatric diagnosis requests and surfaces 988/international crisis helplines on self-harm phrases.
8. **Data Safety Form Answers:**
   - *Does your app collect or share any of the required user data types?* -> **Yes** (when Hosted Proxy & Pro Billing are enabled).
   - *Is all of the user data collected by your app encrypted in transit?* -> **Yes** (TLS 1.3; `usesCleartextTraffic="false"`).
   - *Do you provide a way for users to request that their data is deleted?* -> **Yes** (paste your Account Deletion HTTPS URL from Step 2; in-app 1-tap wipe is also built into Settings).
   - Declare **Device or other IDs** (App functionality / Fraud & quota prevention, ephemeral/deletable), **Purchase history** (App functionality / Subscription management), and **User-entered AI messages** (Processed ephemerally in Hosted Proxy mode; never stored on server disk; 100% on-device in Offline/LAN modes). Note that **BYOK keys** never leave the user's device to Dialectic servers.
9. **Monetize -> Products -> Subscriptions:**
   - Create two subscription products matching [`core/billing.py`](core/billing.py):
     - `dialectic_pro_monthly` (base plan: monthly auto-renewing)
     - `dialectic_pro_yearly` (base plan: annual auto-renewing)
   - Activate base plans before testing purchases.

---

## Step 8 — Closed Testing Track -> Production Launch

For personal developer accounts created after November 2023, Google Play requires a **Closed Testing** phase before unlocking **Production**:

1. Go to **Test and release -> Testing -> Internal testing**, enroll in **Google Play App Signing**, upload `build/aab/app-release.aab`, and add your email under **License testing** so you can test `dialectic_pro_monthly` purchases without real charges.
2. Promote the verified release to **Closed testing (Alpha)**, invite **at least 12 opted-in testers** (keep 15–20 active testers opted in for safety margin), and keep them opted in continuously for **14 days**.
3. Check **Pre-launch report** under **Testing -> Pre-launch report** to verify zero crashes, zero ANRs, and clean accessibility checks on Play's Firebase Test Lab devices.
4. Once the 14-day milestone turns green on your Play Console Dashboard, click **Apply for production**, answer the 3 short questions about your closed test feedback, and promote your `.aab` to **Production** (start with a `20%` staged rollout, monitor vitals for 48 hours, then expand to `100%`).
