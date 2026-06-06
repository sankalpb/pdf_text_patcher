from __future__ import annotations

import json
import re
from pathlib import Path

from .pdf_core import PdfObject, PdfPatchError, find_root_info, make_stream_body, parse_objects, parse_stream, write_pdf
from .text_codec import encode_literal, parse_cmap, unescape_pdf_literal


def regenerate(extracted_dir: Path, output_pdf: Path) -> None:
    template = extracted_dir / "template.pdf"
    text_path = extracted_dir / "text.json"
    layout_path = extracted_dir / "layout.json"
    if not template.exists() or not text_path.exists() or not layout_path.exists():
        raise PdfPatchError("Extraction directory must contain template.pdf, text.json, and layout.json.")

    original = template.read_bytes()
    objects = parse_objects(original)
    root_obj, info_obj = find_root_info(original)
    text_data = json.loads(text_path.read_text(encoding="utf-8"))
    layout_data = json.loads(layout_path.read_text(encoding="utf-8"))
    font_data = layout_data.get("fonts", {})
    replacements = [run for run in text_data.get("runs", []) if run.get("replacement") is not None]

    runs_by_content: dict[int, list[dict]] = {}
    for run in replacements:
        runs_by_content.setdefault(int(run["content_object"]), []).append(run)

    for content_obj_num, runs in runs_by_content.items():
        obj = objects.get(content_obj_num)
        if not obj:
            raise PdfPatchError(f"Content object {content_obj_num} no longer exists in template.pdf.")
        decoded = bytearray(parse_stream(obj).decoded)
        patches: list[tuple[int, int, bytes]] = []
        for run in runs:
            font = run["font"]
            font_info = font_data.get(font)
            if not font_info:
                raise PdfPatchError(f"Missing font metadata for {font}.")
            cmap_obj = font_info.get("to_unicode_object")
            if cmap_obj is None:
                raise PdfPatchError(f"Font {font} has no ToUnicode map; replacement is unsupported.")
            cmap_stream = parse_stream(objects[int(cmap_obj)]).decoded
            cmap, inverse = parse_cmap(cmap_stream)
            replacement = run["replacement"]
            literal = encode_literal(replacement, inverse)
            new_width = _encoded_width(literal, font_info, float(run["font_size"]))
            original_width = float(run.get("original_width") or 0.0)
            start, end = int(run["literal_start"]), int(run["literal_end"])
            current_literal = bytes(decoded[start:end])
            if current_literal.hex() != run["original_literal_hex"]:
                old_text = _decode_current_literal(current_literal, cmap)
                if old_text != run.get("original_text"):
                    raise PdfPatchError(f"Template content changed at {run['run_id']}; refusing to patch stale offsets.")
            if original_width and new_width > original_width + 0.01:
                tm_patch = _fixed_right_edge_tm_patch(bytes(decoded), run, new_width - original_width)
                patches.append(tm_patch)
            patches.append((start, end, literal))

        for start, end, replacement in sorted(patches, reverse=True):
            decoded[start:end] = replacement
        objects[content_obj_num] = PdfObject(content_obj_num, obj.generation, make_stream_body(obj, bytes(decoded)))

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    write_pdf(output_pdf, objects, root_obj=root_obj, info_obj=info_obj)


def _encoded_width(literal: bytes, font_info: dict, font_size: float) -> float:
    widths = font_info.get("widths") or {}
    default_width = float(font_info.get("default_width") or 1000.0)
    raw = unescape_pdf_literal(literal[1:-1])
    total = 0.0
    if len(raw) % 2 == 0:
        for i in range(0, len(raw), 2):
            code = (raw[i] << 8) | raw[i + 1]
            total += float(widths.get(str(code), default_width))
    else:
        total = len(raw) * default_width
    return total * font_size / 1000.0


def _decode_current_literal(literal: bytes, cmap: dict[int, str]) -> str:
    from .text_codec import decode_literal

    if not re.match(rb"^\(.*\)$", literal, re.S):
        return ""
    return decode_literal(literal, cmap)


def _fixed_right_edge_tm_patch(decoded: bytes, run: dict, width_delta: float) -> tuple[int, int, bytes]:
    literal_start = int(run["literal_start"])
    block_start = decoded.rfind(b"BT", 0, literal_start)
    if block_start < 0:
        raise PdfPatchError(f"Cannot shift {run['run_id']}: enclosing text block was not found.")

    search_region = decoded[block_start:literal_start]
    tm_matches = list(
        re.finditer(
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+"
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+"
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+"
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+"
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+"
            rb"(-?[0-9]+(?:\.[0-9]+)?)\s+Tm",
            search_region,
        )
    )
    if not tm_matches:
        raise PdfPatchError(f"Cannot shift {run['run_id']}: no Tm text matrix was found before the text literal.")

    tm = tm_matches[-1]
    x_start = block_start + tm.start(5)
    x_end = block_start + tm.end(5)
    old_x = float(tm.group(5))
    new_x = old_x - width_delta
    return x_start, x_end, _format_pdf_number(new_x)


def _format_pdf_number(value: float) -> bytes:
    return f"{value:.2f}".rstrip("0").rstrip(".").encode("ascii")
