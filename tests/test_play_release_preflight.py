"""Tests for the Google Play Store API 36 pre-flight compliance verifier."""

from __future__ import annotations

from pathlib import Path
import zipfile

from scripts.verify_play_release import ROOT_DIR, run_preflight_checks


def test_repo_passes_all_play_store_preflight_checks() -> None:
    results = run_preflight_checks(ROOT_DIR)
    failures = [r for r in results if not r.passed]
    assert not failures, f"Play Store preflight failures: {failures}"


def test_preflight_detects_contaminated_aab_archive(tmp_path: Path) -> None:
    clean_aab = tmp_path / "clean-release.aab"
    with zipfile.ZipFile(clean_aab, "w") as zf:
        zf.writestr("base/manifest/AndroidManifest.xml", "<manifest/>")

    clean_results = run_preflight_checks(ROOT_DIR, aab_path=clean_aab)
    assert all(r.passed for r in clean_results)

    dirty_aab = tmp_path / "dirty-release.aab"
    with zipfile.ZipFile(dirty_aab, "w") as zf:
        zf.writestr("base/assets/dialectic_os.db", "leaky-sqlite")

    dirty_results = run_preflight_checks(ROOT_DIR, aab_path=dirty_aab)
    aab_check = next(r for r in dirty_results if "AAB archive" in r.name)
    assert aab_check.passed is False
