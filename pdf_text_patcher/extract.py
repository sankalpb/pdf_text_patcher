from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from .pdf_core import PdfObject, PdfPatchError, parse_objects, parse_stream, sha256_file
from .text_codec import decode_literal, parse_cmap


@dataclass
class FontInfo:
    resource: str
    object: int
    metrics_object: int
    to_unicode_object: int | None
    base_font: str | None
    default_width: float
    widths: dict[str, float]


def extract_pdf(input_pdf: Path, out_dir: Path) -> None:
    data = input_pdf.read_bytes()
    objects = parse_objects(data)
    pages = _find_pages(objects)
    if not pages:
        raise PdfPatchError("No simple /Type/Page objects with direct /Contents references were found.")

    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(input_pdf, out_dir / "template.pdf")

    font_infos = _collect_fonts(objects, pages)
    text_runs = []
    layout_pages = []
    warnings = []

    for page_index, (page_obj, content_obj_num) in enumerate(pages):
        content_obj = objects[content_obj_num]
        stream = parse_stream(content_obj)
        page_fonts = _page_font_resources(page_obj.body)
        runs = _extract_text_runs(page_index, content_obj_num, stream.decoded, page_fonts, font_infos)
        text_runs.extend(runs)
        layout_pages.append(_layout_summary(page_index, page_obj, content_obj_num, stream.decoded, runs))

    if not text_runs:
        warnings.append("No editable Tj text runs were found.")

    (out_dir / "layout.json").write_text(
        json.dumps({"pages": layout_pages, "fonts": {k: asdict(v) for k, v in font_infos.items()}}, indent=2),
        encoding="utf-8",
    )
    (out_dir / "text.json").write_text(json.dumps({"runs": text_runs}, indent=2), encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "source_pdf": str(input_pdf),
                "source_sha256": sha256_file(input_pdf),
                "page_count": len(pages),
                "warnings": warnings,
                "compatibility": {
                    "encrypted": False,
                    "normal_objects_only": True,
                    "supported_text_operator": "Tj",
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def analyze_pdf(input_pdf: Path) -> dict:
    data = input_pdf.read_bytes()
    objects = parse_objects(data)
    pages = _find_pages(objects)
    images = sum(1 for obj in objects.values() if b"/Subtype/Image" in obj.body)
    font_refs = sum(1 for obj in objects.values() if b"/Type/Font" in obj.body or b"/Subtype/Type" in obj.body)
    streams = sum(1 for obj in objects.values() if obj.is_stream)
    result = {
        "objects": len(objects),
        "pages": len(pages),
        "streams": streams,
        "images": images,
        "font_objects": font_refs,
        "pages_detail": [],
    }
    font_infos = _collect_fonts(objects, pages)
    for page_index, (page_obj, content_obj_num) in enumerate(pages):
        decoded = parse_stream(objects[content_obj_num]).decoded
        runs = _extract_text_runs(page_index, content_obj_num, decoded, _page_font_resources(page_obj.body), font_infos)
        result["pages_detail"].append(
            {
                "page_index": page_index,
                "content_object": content_obj_num,
                "media_box": _media_box(page_obj.body),
                "text_runs": len(runs),
                "rectangles": len(re.findall(rb"\sre(?:\s|$)", decoded)),
                "images_drawn": len(re.findall(rb"/[A-Za-z0-9_.-]+\s+Do", decoded)),
            }
        )
    return result


def _find_pages(objects: dict[int, PdfObject]) -> list[tuple[PdfObject, int]]:
    pages = []
    for obj in objects.values():
        if re.search(rb"/Type\s*/Page\b", obj.body) and not re.search(rb"/Type\s*/Pages\b", obj.body):
            contents = re.search(rb"/Contents\s+(\d+)\s+0\s+R", obj.body)
            if contents:
                pages.append((obj, int(contents.group(1))))
    return sorted(pages, key=lambda item: item[0].number)


def _page_font_resources(page_body: bytes) -> dict[str, int]:
    fonts: dict[str, int] = {}
    font_match = re.search(rb"/Font\s*<<(.*?)>>", page_body, re.S)
    if not font_match:
        return fonts
    for name, obj in re.findall(rb"/([A-Za-z0-9_.-]+)\s+(\d+)\s+0\s+R", font_match.group(1)):
        fonts[name.decode("ascii")] = int(obj)
    return fonts


def _font_widths(font_body: bytes) -> tuple[dict[str, float], float]:
    default_width = 1000.0
    dw = re.search(rb"/DW\s+([0-9.]+)", font_body)
    if dw:
        default_width = float(dw.group(1))
    widths: dict[str, float] = {}
    w_match = re.search(rb"/W\s*\[(.*?)\]\s*>>", font_body, re.S)
    if not w_match:
        return widths, default_width
    tokens = re.findall(rb"\[|\]|-?\d+(?:\.\d+)?", w_match.group(1))
    i = 0
    while i < len(tokens):
        if tokens[i] in (b"[", b"]"):
            i += 1
            continue
        start = int(float(tokens[i]))
        i += 1
        if i < len(tokens) and tokens[i] == b"[":
            i += 1
            code = start
            while i < len(tokens) and tokens[i] != b"]":
                widths[str(code)] = float(tokens[i])
                code += 1
                i += 1
            i += 1
        elif i + 1 < len(tokens):
            end = int(float(tokens[i]))
            width = float(tokens[i + 1])
            i += 2
            for code in range(start, end + 1):
                widths[str(code)] = width
    return widths, default_width


def _extract_text_runs(
    page_index: int,
    content_obj_num: int,
    decoded: bytes,
    page_fonts: dict[str, int],
    font_infos: dict[str, FontInfo],
) -> list[dict]:
    runs = []
    run_idx = 0
    for block_match in re.finditer(rb"BT\s*(.*?)\s*ET", decoded, re.S):
        block = block_match.group(1)
        literal_match = re.search(rb"(\((?:\\.|[^\\)])*\))\s*Tj", block, re.S)
        if not literal_match:
            continue
        font_match = re.search(rb"/([A-Za-z0-9_.-]+)\s+([0-9.]+)\s+Tf", block)
        tm_match = re.search(rb"(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+Tm", block)
        if not font_match:
            continue
        font_name = font_match.group(1).decode("ascii")
        font_size = float(font_match.group(2))
        font_info = font_infos.get(font_name)
        literal = literal_match.group(1)
        cmap = _cmap_for_font_name(font_name, font_infos)
        text = decode_literal(literal, cmap) if cmap else ""
        if text == "":
            continue
        start = block_match.start(1) + literal_match.start(1)
        end = block_match.start(1) + literal_match.end(1)
        matrix = [float(tm_match.group(i)) for i in range(1, 7)] if tm_match else None
        width = _text_width(literal, font_info, font_size) if font_info else None
        runs.append(
            {
                "run_id": f"p{page_index}-r{run_idx}",
                "page_index": page_index,
                "content_object": content_obj_num,
                "operator": "Tj",
                "font": font_name,
                "font_object": page_fonts.get(font_name),
                "font_size": font_size,
                "text_matrix": matrix,
                "x": matrix[4] if matrix else None,
                "y": matrix[5] if matrix else None,
                "text": text,
                "original_text": text,
                "original_literal_hex": literal.hex(),
                "literal_start": start,
                "literal_end": end,
                "original_width": width,
                "replacement": None,
            }
        )
        run_idx += 1
    return runs


def _cmap_for_font_name(font_name: str, font_infos: dict[str, FontInfo]) -> dict[int, str]:
    info = font_infos.get(font_name)
    if not info or info.to_unicode_object is None:
        return {}
    return _CMAP_CACHE.get(info.to_unicode_object, {})


_CMAP_CACHE: dict[int, dict[int, str]] = {}


def _collect_fonts(objects: dict[int, PdfObject], pages: list[tuple[PdfObject, int]]) -> dict[str, FontInfo]:
    infos: dict[str, FontInfo] = {}
    _CMAP_CACHE.clear()
    for page_obj, _ in pages:
        for resource, font_obj_num in _page_font_resources(page_obj.body).items():
            font_obj = objects.get(font_obj_num)
            if not font_obj:
                continue
            to_unicode = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", font_obj.body)
            cmap_obj_num = int(to_unicode.group(1)) if to_unicode else None
            base_font = None
            base_match = re.search(rb"/BaseFont/?([A-Za-z0-9+_.-]+)", font_obj.body)
            if base_match:
                base_font = base_match.group(1).decode("latin1", "replace")
            metrics_obj_num = _descendant_font_object(font_obj.body) or font_obj_num
            metrics_obj = objects.get(metrics_obj_num, font_obj)
            widths, default_width = _font_widths(metrics_obj.body)
            if cmap_obj_num and cmap_obj_num in objects:
                cmap, _ = parse_cmap(parse_stream(objects[cmap_obj_num]).decoded)
                _CMAP_CACHE[cmap_obj_num] = cmap
            infos[resource] = FontInfo(
                resource,
                font_obj_num,
                metrics_obj_num,
                cmap_obj_num,
                base_font,
                default_width,
                widths,
            )
    return infos


def _descendant_font_object(font_body: bytes) -> int | None:
    match = re.search(rb"/DescendantFonts\s*\[\s*(\d+)\s+0\s+R\s*\]", font_body)
    return int(match.group(1)) if match else None


def _text_width(literal: bytes, font_info: FontInfo | None, font_size: float) -> float:
    if not font_info:
        return 0.0
    from .text_codec import unescape_pdf_literal

    raw = unescape_pdf_literal(literal[1:-1])
    total = 0.0
    if len(raw) % 2 == 0:
        for i in range(0, len(raw), 2):
            code = (raw[i] << 8) | raw[i + 1]
            total += float(font_info.widths.get(str(code), font_info.default_width))
    else:
        total = len(raw) * font_info.default_width
    return total * font_size / 1000.0


def _layout_summary(page_index: int, page_obj: PdfObject, content_obj_num: int, decoded: bytes, runs: list[dict]) -> dict:
    return {
        "page_index": page_index,
        "page_object": page_obj.number,
        "content_object": content_obj_num,
        "media_box": _media_box(page_obj.body),
        "text_run_count": len(runs),
        "rectangle_count": len(re.findall(rb"\sre(?:\s|$)", decoded)),
        "image_draw_count": len(re.findall(rb"/[A-Za-z0-9_.-]+\s+Do", decoded)),
        "text_placeholders": [
            {
                "run_id": run["run_id"],
                "content_object": run["content_object"],
                "literal_start": run["literal_start"],
                "literal_end": run["literal_end"],
            }
            for run in runs
        ],
    }


def _media_box(page_body: bytes) -> list[float] | None:
    match = re.search(rb"/MediaBox\s*\[\s*([^\]]+)\]", page_body)
    if not match:
        return None
    return [float(x) for x in re.findall(rb"-?[0-9.]+", match.group(1))]
