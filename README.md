# DIALECTIC OS

![DIALECTIC OS Feature Banner](assets/feature_graphic.png)

Local-first, cross-platform Python application (**Ubuntu Linux + Android** via Flet), reproducible 4-condition ablation harness, and IEEEtran LaTeX paper artifact for **schema-constrained anti-sycophancy dialectic loops with energy-gated self-critique**.

---

## How to Use the App (Quick Tour)

1. **Critique Tab (Adversarial Arena)**
   - Click any **`Quick Presets`** chip (*Try Sycophancy Trap*, *Try Contradiction Test*, *Try Low-Energy Guardrail*) to test in 1 click, **or** type your own technical plan/hypothesis into the full-width claim editor and click **Execute Adversarial Critique**.
   - Works **100% offline out-of-the-box** via the deterministic dialectic engine, or connects live to Ollama (`temperature=0`) when `ollama serve` is running.
   - Returns a strict 7-panel critique: *Steelman*, *Hidden Assumption*, *Cognitive Flaw/Bias*, *Opposing Tradition*, *Blunt Counter-Argument*, *Empirical Falsification Test*, and *Uncomfortable Question*, plus automatic cross-turn contradiction alerts.
2. **Daily Stats Tab (Visual Telemetry & Charts)**
   - Displays circular radial gauges for your **0–100 Consistency Score**, **7-Day Rolling Focus**, **Discomfort Streak**, and **Recovery Guardrail**, alongside a vertical **7-Day Focus Bar Chart** and **Cognitive Flaw Distribution**.
   - Log today's energy (`High`, `Medium`, `Low`), focus minutes, sleep hours, and discomfort rep. On **`Low`** energy days, your focus target scales automatically to **60% (`108 min`)** so recovery doesn't break consistency.
3. **Trait Forge Tab**
   - Check off your 6 daily high-composure protocols (or forge custom ones). Toggling any checkbox updates today's Consistency Score live.
4. **Roadmap Tab**
   - Filter across **12 Systems & AI/ML engineering nodes** (`All`, `Systems`, `AI/ML`), review side-by-side **Pros vs. Cons**, skill tags, and proof-of-work artifacts, and advance nodes (`Locked` -> `In Progress` -> `Mastered`).
5. **Top-Right Icons (`?` and `⚙`)**
   - Click **`?`** anytime for the in-app Quick-Start Guide.
   - Click **`⚙`** to configure `OLLAMA_HOST` (e.g., `http://127.0.0.1:11434` locally or `http://100.64.x.x:11434` from Android over Tailscale) and ping the server.

---

## Quickstart (Ubuntu Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1. Run full offline unit & UI smoke test suite
pytest -v

# 2. Launch the upgraded Flet desktop app
python main.py

# 3. Run reproducible offline dry-run ablation (populates eval/results.json & eval/results.csv)
python -m eval.harness --dry-run --seeds 7 19 42

# 4. (Optional) Connect a live local Ollama model
ollama pull llama3.2:3b
OLLAMA_HOST=http://127.0.0.1:11434 python main.py
```

---

## Google Play Store Packaging (`.aab` / `.apk`)

See **[PLAYSTORE_RELEASE.md](PLAYSTORE_RELEASE.md)** for full step-by-step instructions to build a signed Android App Bundle (`flet build aab`) using `pyproject.toml` and upload `assets/icon.png` (`512×512`) and `assets/feature_graphic.png` (`1024×500`) to Google Play Console.
