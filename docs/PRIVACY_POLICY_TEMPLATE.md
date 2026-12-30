# Privacy Policy — Dialectic (`org.dialecticos`)

**Effective Date:** December 30, 2026  
**Developer / Controller:** DIALECTIC OS Lab (`[replace-with-support-email@yourdomain.com]`)

Dialectic is a local-first epistemic reasoning and conversational AI application. We design our software so your conversations, notes, and API keys stay under your control.

## 1. Data Stored Locally on Your Device
- **Conversations & Attachments:** Stored locally in your device's private application database (`SQLite`, with Android cloud auto-backup disabled via `allowBackup="false"`).
- **Workspace Memory Vault (Opt-In Only):** Disabled by default. When enabled by you, extracted claims and semantic vectors stay in your local SQLite database and can be inspected, edited, pinned, or wiped at any time.
- **Bring-Your-Own-Key (BYOK) Credentials:** If you enter an OpenAI, Anthropic, or Google Gemini API key, it is stored exclusively in your operating system's hardware-backed keystore (Android Keystore / Linux Secret Service) and is **never** transmitted to Dialectic servers.

## 2. Data Processed When Using Hosted Proxy Mode
- **Ephemeral Prompt Transit:** When routed through the Dialectic Hosted Proxy, your active prompt context is transmitted over TLS 1.3 solely to stream the model response and enforce daily quota limits. Prompts are not written to persistent proxy storage or used to train foundation models.
- **Anonymous Device / Subscription Identifier:** Used solely to enforce Free-tier daily quotas and validate Google Play Billing subscription entitlements (`dialectic_pro_monthly`, `dialectic_pro_yearly`).
- **Crash & Latency Diagnostics (Opt-In):** Redacted error codes and token latency metrics are stored locally unless you explicitly share diagnostics with support.

## 3. Non-Clinical Disclaimer
Dialectic is an analytical reasoning and writing tool. It does **not** provide medical, psychiatric, clinical, legal, or crisis intervention advice.

## 4. Data Export & Account Deletion
- **In-App Export:** Open **Settings -> Routing, Pro Billing & Privacy -> Export All Data (.zip)** at any time.
- **In-App Instant Wipe:** Open **Settings -> Delete Account & Wipe All Local Data** to erase all local SQLite chats, memories, attachments, secure-storage keys, and hosted proxy entitlement records immediately.
- **Web Deletion Request:** You may also request remote record deletion without opening the app at `[https://yourdomain.com/delete-account]`.
