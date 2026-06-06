from __future__ import annotations

import json
from pathlib import Path

import pytest

from pdf_text_patcher.extract import analyze_pdf, extract_pdf
from pdf_text_patcher.pdf_core import PdfPatchError
from pdf_text_patcher.regen import regenerate
from pdf_text_patcher.replace import replace_text


ROOT = Path(__file__).resolve().parents[1]


def _compatible_samples() -> list[Path]:
    samples = []
    for path in sorted(ROOT.glob("*.pdf")):
        if path.name.startswith("rsu-"):
            continue
        try:
            summary = analyze_pdf(path)
        except Exception:
            continue
        detail = summary["pages_detail"][0]
        if detail["text_runs"] >= 20 and detail["rectangles"] >= 20:
            samples.append(path)
    return samples


SAMPLES = _compatible_samples()
SAMPLE = SAMPLES[0] if SAMPLES else None


def _sample_or_skip() -> Path:
    if SAMPLE is None:
        pytest.skip("No compatible PDF fixture is available")
    return SAMPLE


def _runs(path: Path, tmp_path: Path) -> list[dict]:
    out_dir = tmp_path / f"extracted-{path.stem}"
    extract_pdf(path, out_dir)
    return json.loads((out_dir / "text.json").read_text(encoding="utf-8"))["runs"]


def _replacement_pair(runs: list[dict]) -> tuple[dict, str]:
    for run in runs:
        text = run["text"]
        if len(text) >= 6 and all(ch.isalpha() or ch == " " for ch in text):
            replacement = text.split()[0] if " " in text else text[:-1]
            if replacement and replacement != text:
                return run, replacement
    raise AssertionError("No suitable replacement candidate found")


def test_analyze_sample_elements() -> None:
    sample = _sample_or_skip()
    summary = analyze_pdf(sample)

    assert summary["pages"] == 1
    assert summary["images"] == 1
    assert summary["pages_detail"][0]["text_runs"] == 105
    assert summary["pages_detail"][0]["rectangles"] == 106
    assert summary["pages_detail"][0]["images_drawn"] == 1


def test_extract_decodes_font_mapped_text(tmp_path: Path) -> None:
    sample = _sample_or_skip()
    out_dir = tmp_path / "extracted"
    extract_pdf(sample, out_dir)

    text = json.loads((out_dir / "text.json").read_text(encoding="utf-8"))
    runs = text["runs"]

    assert len(runs) == 105
    assert any(run["text"] and "\ufffd" not in run["text"] for run in runs)
    assert all(run["font"] for run in runs)
    assert (out_dir / "template.pdf").exists()
    assert (out_dir / "layout.json").exists()
    assert (out_dir / "manifest.json").exists()


def test_extract_uses_descendant_font_widths_for_numeric_alignment(tmp_path: Path) -> None:
    sample = _sample_or_skip()
    runs = _runs(sample, tmp_path)
    numeric_run = next(run for run in runs if run["text"] == "1,000")

    assert numeric_run["original_width"] < 25


def test_replace_and_regenerate_preserves_structure(tmp_path: Path) -> None:
    out_dir = tmp_path / "extracted"
    output_pdf = tmp_path / "output.pdf"
    verify_dir = tmp_path / "verify"

    sample = _sample_or_skip()
    extract_pdf(sample, out_dir)
    source_runs = json.loads((out_dir / "text.json").read_text(encoding="utf-8"))["runs"]
    original_run, replacement = _replacement_pair(source_runs)
    replace_text(out_dir, original_run["text"], replacement, run_id=original_run["run_id"])
    regenerate(out_dir, output_pdf)
    extract_pdf(output_pdf, verify_dir)

    summary = analyze_pdf(output_pdf)
    verify_text = json.loads((verify_dir / "text.json").read_text(encoding="utf-8"))
    runs = {run["run_id"]: run["text"] for run in verify_text["runs"]}

    assert summary["pages_detail"][0]["rectangles"] == 106
    assert summary["pages_detail"][0]["images_drawn"] == 1
    assert runs[original_run["run_id"]] == replacement


def test_regenerate_shifts_wider_replacement_left(tmp_path: Path) -> None:
    out_dir = tmp_path / "extracted"
    output_pdf = tmp_path / "wide.pdf"
    verify_dir = tmp_path / "verify"

    sample = _sample_or_skip()
    extract_pdf(sample, out_dir)
    source_text = json.loads((out_dir / "text.json").read_text(encoding="utf-8"))
    original_run = next(run for run in source_text["runs"] if run["text"] == "1,000")

    replace_text(out_dir, original_run["text"], "1,000,000", run_id=original_run["run_id"])
    regenerate(out_dir, output_pdf)
    extract_pdf(output_pdf, verify_dir)

    verify_text = json.loads((verify_dir / "text.json").read_text(encoding="utf-8"))
    shifted_run = next(run for run in verify_text["runs"] if run["run_id"] == original_run["run_id"])

    assert shifted_run["text"] == "1,000,000"
    assert shifted_run["x"] < original_run["x"]
    assert shifted_run["x"] + shifted_run["original_width"] == pytest.approx(
        original_run["x"] + original_run["original_width"],
        abs=0.02,
    )


def test_replace_requires_exact_single_run_match(tmp_path: Path) -> None:
    sample = _sample_or_skip()
    out_dir = tmp_path / "extracted"
    extract_pdf(sample, out_dir)

    with pytest.raises(PdfPatchError, match="No exact single-run match"):
        replace_text(out_dir, "missing", "replacement")
