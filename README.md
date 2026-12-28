# Dialectic OS v2 — Conversation-First Anti-Sycophancy AI

A calm, fast, local-first AI chat application (**Android Play Store API 36 + Ubuntu Linux + Browser**) paired with a reproducible research ablation harness and IEEEtran paper artifact.

## Key Differentiators
- **Conversation First, Zero Dashboard Clutter:** Adaptive Dark/Light full-bleed chat feed, 33 ms frame-paced streaming, Markdown + 1-tap copyable code blocks, Stop/Regenerate, non-destructive **Edit & Branch (`< 1/2 >`)**, and collapsible **`Dialectic Audit`** drawers (`Steelman`, `Hidden Assumption`, `Logical Flaw`, `Opposing Tradition`, `Falsification Test`, `Uncomfortable Question`).
- **4 Reasoning Personas:** `Standard`, `Adversary · No-Sycophancy` (`temperature=0`), `Socratic`, and `Systems`.
- **Multi-Provider Routing:** Hosted FastAPI SSE Proxy (`proxy/app.py`, zero keys in client binary), OS-Keystore BYOK (`OpenAI`, `Anthropic`, `Google Gemini`), Self-Hosted / LAN / Tailscale `Ollama`, and a deterministic zero-network **Offline Fallback**.
- **Opt-In Local Memory & Contradiction Detection:** Per-workspace SQLite WAL + FTS5 `<5ms` search, local TF-IDF semantic recall, contradiction alerts against prior commitments, PII-redacted share cards, 1-tap ZIP data export, and full data wipe.

## Quick Start (Ubuntu Linux / macOS / Windows)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt flet-web fastapi

# Launch in browser mode (recommended on Ubuntu Wayland to avoid GPU subsurface blank windows)
python main.py --web

# Or launch native desktop window
python main.py
```

## Run Offline Test Suite & Research Ablation Harness

```bash
pytest -q
python -m eval.harness --dry-run --seeds 7 19 42
```

See [PLAYSTORE_RELEASE.md](PLAYSTORE_RELEASE.md) for Android 16 (API 36) `.aab` signing and Hosted SSE Proxy deployment.
