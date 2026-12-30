"""Automated Google Play Store (Android 16 / API 36) pre-flight security & compliance auditor.

Run before `flet build aab` (and optionally pass `--aab build/aab/app-release.aab` afterwards)
to verify permission minimization, 16 KB page-alignment config, zero leaked secrets/databases,
store graphic assets, and Generative AI / Data Safety policy hooks.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tomllib
import zipfile

ROOT_DIR = Path(__file__).resolve().parents[1]

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{24,}\b")),
    ("Google AI key", re.compile(r"\bAIzaSy[A-Za-z0-9_-]{33}\b")),
)

REQUIRED_STRIPPED_PERMISSIONS: tuple[str, ...] = (
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_AUDIO",
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_COARSE_LOCATION",
)

REQUIRED_BUNDLE_EXCLUDES: tuple[str, ...] = (
    "tests",
    "eval",
    "paper",
    "proxy",
    "*.db",
    "*.jks",
    ".env",
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


def run_preflight_checks(repo_root: Path = ROOT_DIR, aab_path: Path | None = None) -> list[CheckResult]:
    """Execute all Play Store security, manifest, asset, and policy checks."""
    results: list[CheckResult] = []
    pyproject_file = repo_root / "pyproject.toml"
    if not pyproject_file.exists():
        return [CheckResult("pyproject.toml exists", False, f"Missing {pyproject_file}")]

    data = tomllib.loads(pyproject_file.read_text(encoding="utf-8"))
    flet_cfg = data.get("tool", {}).get("flet", {})
    app_cfg = flet_cfg.get("app", {})
    android_cfg = flet_cfg.get("android", {})
    manifest_app = android_cfg.get("manifest_application", {})
    perms = android_cfg.get("permission", {})

    # 1. Package identity & versioning
    org = str(flet_cfg.get("org", ""))
    build_num = int(flet_cfg.get("build_number", 0))
    results.append(
        CheckResult(
            "App identity & versionCode",
            bool(org and "." in org and build_num >= 1),
            f"org={org!r}, build_number={build_num}",
        )
    )

    # 2. 16 KB page alignment & R8 / ProGuard rules
    legacy_pkg = android_cfg.get("legacy_packaging", False)
    proguard_on = bool(android_cfg.get("proguard_default_rules", False))
    proguard_rules = android_cfg.get("proguard_rules", [])
    results.append(
        CheckResult(
            "16 KB native page alignment & R8 rules",
            (legacy_pkg is False) and proguard_on and len(proguard_rules) >= 2,
            f"legacy_packaging={legacy_pkg}, proguard_default_rules={proguard_on}, rules={len(proguard_rules)}",
        )
    )

    # 3. Backup & cleartext hardening
    allow_backup = str(manifest_app.get("allowBackup", "")).lower()
    cleartext = str(manifest_app.get("usesCleartextTraffic", "")).lower()
    results.append(
        CheckResult(
            "Android backup & cleartext hardening",
            allow_backup == "false" and cleartext == "false",
            f"allowBackup={allow_backup!r}, usesCleartextTraffic={cleartext!r}",
        )
    )

    # 4. Stripped media & location permissions (Google Play Photo/Video policy)
    missing_strips = [p for p in REQUIRED_STRIPPED_PERMISSIONS if perms.get(p) is not False]
    manual_aidl_billing = "com.android.vending.BILLING" in perms
    results.append(
        CheckResult(
            "Permission minimization (no media/location/manual AIDL)",
            not missing_strips and not manual_aidl_billing,
            "All restricted scopes stripped" if not missing_strips else f"Unstripped: {missing_strips}",
        )
    )

    # 5. Bundle exclusion rules
    excludes = set(app_cfg.get("exclude", []))
    missing_excludes = [item for item in REQUIRED_BUNDLE_EXCLUDES if item not in excludes]
    results.append(
        CheckResult(
            "Sensitive & dev artifacts excluded from .aab",
            not missing_excludes,
            "All required patterns excluded" if not missing_excludes else f"Missing excludes: {missing_excludes}",
        )
    )

    # 6. Store assets presence
    required_assets = ("assets/icon.png", "assets/splash.png", "assets/feature_graphic.png")
    missing_assets = [
        rel for rel in required_assets if not (repo_root / rel).exists() or (repo_root / rel).stat().st_size < 1024
    ]
    results.append(
        CheckResult(
            "Play Store icon, splash & feature graphic assets",
            not missing_assets,
            "All graphic assets verified" if not missing_assets else f"Missing/invalid: {missing_assets}",
        )
    )

    # 7. Zero hardcoded API keys or stray keystores / .env files
    leaked_items: list[str] = []
    skip_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", "exports", "dialectic_attachments"}
    for path in repo_root.rglob("*"):
        if any(part in skip_dirs for part in path.parts) or not path.is_file():
            continue
        rel_name = path.relative_to(repo_root).as_posix()
        if path.name == ".env" or path.suffix in {".jks", ".keystore"}:
            leaked_items.append(f"Forbidden file: {rel_name}")
            continue
        if "tests" in path.parts:
            continue
        if path.suffix in {".py", ".toml", ".md", ".json", ".yaml", ".yml", ".dart"}:
            content = path.read_text(encoding="utf-8", errors="ignore")
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(content):
                    leaked_items.append(f"{label} in {rel_name}")
    results.append(
        CheckResult(
            "Zero hardcoded API keys or keystores in source",
            not leaked_items,
            "Clean" if not leaked_items else "; ".join(leaked_items[:5]),
        )
    )

    # 8. Mandatory Generative AI & Account Deletion policy hooks
    adversary_src = (repo_root / "core" / "adversary.py").read_text(encoding="utf-8")
    db_src = (repo_root / "core" / "db.py").read_text(encoding="utf-8")
    exporter_src = (repo_root / "core" / "exporter.py").read_text(encoding="utf-8")
    proxy_src = (repo_root / "proxy" / "app.py").read_text(encoding="utf-8")
    hooks_ok = (
        "check_non_clinical_safety_boundary" in adversary_src
        and "def flag_message" in db_src
        and "def wipe_all_user_data" in db_src
        and "def export_full_user_data_zip" in exporter_src
        and "/v1/account" in proxy_src
    )
    results.append(
        CheckResult(
            "Generative AI reporting, non-clinical gate & account wipe hooks",
            hooks_ok,
            "All policy hooks present" if hooks_ok else "One or more required policy functions missing",
        )
    )

    # 9. Optional built .aab archive inspection
    if aab_path is not None:
        if not aab_path.exists():
            results.append(CheckResult("AAB archive inspection", False, f"AAB not found: {aab_path}"))
        else:
            with zipfile.ZipFile(aab_path, "r") as zf:
                bad_entries = [
                    n for n in zf.namelist() if n.endswith((".db", ".db-wal", ".env", ".jks", ".keystore"))
                ]
            results.append(
                CheckResult(
                    "AAB archive free of .db / .env / .jks leaks",
                    not bad_entries,
                    "Clean AAB" if not bad_entries else f"Leaked entries: {bad_entries}",
                )
            )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Google Play Store release readiness.")
    parser.add_argument("--aab", type=Path, default=None, help="Optional path to built app-release.aab")
    args = parser.parse_args()

    checks = run_preflight_checks(ROOT_DIR, aab_path=args.aab)
    failed = 0
    print("=== Dialectic OS — Google Play Store Pre-Flight Audit ===")
    for item in checks:
        tag = "PASS" if item.passed else "FAIL"
        if not item.passed:
            failed += 1
        print(f"[{tag}] {item.name}: {item.detail}")

    if failed:
        print(f"\nAudit FAILED ({failed} check(s) need attention).")
        return 1
    print(f"\nAll {len(checks)} Play Store pre-flight checks PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
