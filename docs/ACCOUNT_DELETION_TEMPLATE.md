# Account & Data Deletion — Dialectic (`org.dialecticos`)

Google Play requires a public web page explaining how users can delete their account and associated data even after uninstalling the app. Host this page (for example via GitHub Pages) and paste its HTTPS URL into **Play Console -> App content -> Data safety -> Account deletion**.

---

## Option 1: Instant In-App Deletion (Recommended)
1. Open **Dialectic**.
2. Open the side drawer and tap **Routing, Pro Billing & Privacy**.
3. Scroll to **Privacy, Export & Account Wipe** and tap **Delete Account & Wipe All Local Data**.
4. Confirm deletion. This immediately erases:
   - All local chat threads, branches, dialectic audits, and attachments.
   - All Workspace Memory Vault entries and usage ledgers.
   - Any BYOK API keys and entitlement tokens stored in OS Secure Storage.
   - Any server-side quota/entitlement record via `DELETE /v1/account`.

## Option 2: Web / Email Deletion Request (If App Is Already Uninstalled)
Because local chats and memories reside solely on your device, uninstalling **Dialectic** permanently removes all on-device databases and Android Keystore entries immediately.

If you purchased **Dialectic Pro** or used the **Hosted Proxy** and wish to purge your server-side subscription entitlement / device identifier record:
- Send an email to **`[replace-with-support-email@yourdomain.com]`** with the subject **`Delete Dialectic Record`** and include your Google Play Order ID (`GPA.xxxx-xxxx-xxxx-xxxxx`) or device token if saved.
- All matching server-side entitlement and rate-limit records are permanently purged within **7 business days** (excluding statutory tax/accounting records retained directly by Google Play).
