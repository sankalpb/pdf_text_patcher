from __future__ import annotations

import json
from pathlib import Path

from .pdf_core import PdfPatchError


def replace_text(extracted_dir: Path, old: str, new: str, run_id: str | None = None) -> None:
    text_path = extracted_dir / "text.json"
    if not text_path.exists():
        raise PdfPatchError(f"Missing extraction file: {text_path}")
    data = json.loads(text_path.read_text(encoding="utf-8"))
    runs = data.get("runs", [])
    matches = [run for run in runs if run.get("text") == old]
    if run_id is not None:
        matches = [run for run in runs if run.get("run_id") == run_id and run.get("text") == old]
    if not matches:
        raise PdfPatchError("No exact single-run match found for the requested old text.")
    if len(matches) > 1:
        ids = ", ".join(run["run_id"] for run in matches)
        raise PdfPatchError(f"Replacement is ambiguous. Provide --run-id with one of: {ids}")
    match = matches[0]
    match["replacement"] = new
    match["text"] = new
    text_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
