"""Verification tests ensuring paper/main.tex stays synchronized with RawCritique and prompt hashes."""

from __future__ import annotations

from pathlib import Path

from core.adversary import RawCritique, compute_prompt_hash, compute_schema_hash
from eval.harness import CONDITION_PROMPTS


def test_ieee_paper_artifact_structure_and_hash_sync() -> None:
    paper_path = Path(__file__).resolve().parent.parent / "paper" / "main.tex"
    assert paper_path.exists()
    tex = paper_path.read_text(encoding="utf-8")

    assert r"\documentclass[conference]{IEEEtran}" in tex
    for required_section in (
        r"\section{Introduction}",
        r"\section{Problem Formulation}",
        r"\section{System Architecture \& Methodology}",
        r"\section{Experimental Setup \& Multi-Seed Ablation}",
        r"\section{Limitations}",
        r"\section{Ethics, Privacy \& Non-Clinical Framing}",
        r"\section{Reproducibility}",
    ):
        assert required_section in tex

    # Verify canonical RawCritique schema hash and all 4 condition prompt hash prefixes match code.
    schema_hash = compute_schema_hash(RawCritique)
    assert schema_hash in tex

    for condition, prompt_text in CONDITION_PROMPTS.items():
        prefix = compute_prompt_hash(prompt_text)[:8]
        assert prefix in tex, f"Prompt hash prefix {prefix} for {condition} missing in paper/main.tex"

    assert r"\usepackage{graphicx}" in tex
    assert tex.count(r"\begin{") == tex.count(r"\end{")

