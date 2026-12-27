# Publishing DIALECTIC OS to Google Play Store & GitHub

This project includes pre-configured packaging in `pyproject.toml` and ready-to-upload Google Play Console graphics in `assets/`:
- **`assets/icon.png`** — `512 × 512 px` 32-bit PNG (Google Play Store High-Res App Icon & Flet Adaptive Launcher Icon)
- **`assets/feature_graphic.png`** — `1024 × 500 px` PNG (Google Play Store Feature Graphic Banner)
- **`assets/splash.png`** — `512 × 512 px` PNG (Android & Desktop dark obsidian splash screen)

---

## Part 1 — Build Signed Android App Bundle (`.aab`) for Google Play Store

Google Play requires a signed **Android App Bundle (`.aab`)** rather than a raw `.apk`.

### 1. Prerequisites on Ubuntu Linux
Install Flutter SDK + Android SDK Command-Line Tools + Java 17 (Flet's `flet doctor` checks and guides any missing piece):
```bash
source .venv/bin/activate
pip install "flet[all]>=1.2.1"
flet doctor
```

### 2. Generate Your Private Upload Keystore (One-Time)
Keep `upload-keystore.jks` outside git (`.gitignore` already blocks `*.jks` and `*.keystore`):
```bash
keytool -genkey -v \
  -keystore ~/dialectic-os-upload.jks \
  -storetype JKS \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -alias dialectic-upload
```

### 3. Build the Signed `.aab` Bundle
```bash
flet build aab \
  --org org.dialecticos \
  --product "DIALECTIC OS" \
  --build-version 1.0.0 \
  --build-number 1 \
  --android-signing-key-store ~/dialectic-os-upload.jks \
  --android-signing-key-alias dialectic-upload \
  --android-signing-key-store-password "<YOUR_KEYSTORE_PASSWORD>" \
  --android-signing-key-password "<YOUR_KEY_PASSWORD>"
```
Output location: `build/aab/app-release.aab`.

*(Tip: To test directly on your Android phone via USB or local file transfer before Play Store review, build an installable APK with `flet build apk`.)*

### 4. Upload to Google Play Console
1. Create a Google Play Developer account at https://play.google.com/console ($25 one-time registration).
2. Click **Create app** -> Name: **DIALECTIC OS**, Free/Paid, and accept declarations.
3. Under **Grow -> Store presence -> Main store listing**:
   - Upload **`assets/icon.png`** (`512 × 512`) as **App icon**.
   - Upload **`assets/feature_graphic.png`** (`1024 × 500`) as **Feature graphic**.
   - Add 2–4 phone screenshots (capture the Critique, Daily Stats, Trait Forge, and Roadmap tabs).
4. Under **App content -> Data safety**:
   - Declare **No data collected or shared with third parties** (all SQLite data stays strictly on-device; optional LAN/Tailscale Ollama connects only to user-configured private hosts).
   - Category: **Productivity / Education** (explicitly non-medical / non-clinical epistemic workflow tool).
5. Under **Test and release -> Testing -> Internal testing** (or **Production**):
   - Upload `build/aab/app-release.aab` and roll out!

---

## Part 2 — Connecting Android to Your Ubuntu Ollama Server (Optional)

Out of the box on Android, **DIALECTIC OS** runs 100% offline using its deterministic local critique engine. To use a live quantized LLM (`llama3.2:3b`, `qwen2.5:7b`, etc.) hosted on your Ubuntu PC:
1. Install Tailscale on both Ubuntu and Android (or use the same Wi-Fi LAN).
2. Start Ollama on Ubuntu bound to your network interface:
   ```bash
   OLLAMA_HOST=0.0.0.0:11434 ollama serve
   ```
3. In the Android app, tap the top-right **Settings (⚙)** icon, enter `http://<UBUNTU_TAILSCALE_IP>:11434`, and tap **Save Endpoint**.
