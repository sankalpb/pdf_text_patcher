# PDF Text Patcher

Patch text in simple digital PDFs while preserving the original layout. The tool extracts a PDF into a reusable template plus JSON manifests, records exact text replacements, then regenerates the PDF by changing only text operands and, for wider replacements, shifting the text left so the original right edge stays fixed.

Best fit: PDFs with selectable text, images, vector/table rectangles, and embedded fonts. Not for scanned/OCR-only PDFs or structural layout edits.

## Basic Usage

```powershell
python -m pdf_text_patcher analyze input.pdf
python -m pdf_text_patcher extract input.pdf extracted
python -m pdf_text_patcher replace extracted "old text" "new text" --run-id p0-r12
python -m pdf_text_patcher regen extracted output.pdf
```

Extraction writes:

- `template.pdf`
- `layout.json`
- `text.json`
- `manifest.json`

Inspect `text.json` to find exact text and `run_id`. Prefer `--run-id` because amounts and labels often repeat.

## Commands

```text
python -m pdf_text_patcher analyze <input_pdf>
```

Prints JSON summary: object count, pages, streams, images, fonts, text runs, rectangles, and image draws.

```text
python -m pdf_text_patcher extract <input_pdf> <out_dir>
```

Copies the source PDF as `template.pdf` and writes layout/text/manifest JSON into `<out_dir>`.

```text
python -m pdf_text_patcher replace <extracted_dir> <old_text> <new_text> [--run-id RUN_ID]
```

Records one exact replacement in `<extracted_dir>/text.json`.

```text
python -m pdf_text_patcher regen <extracted_dir> <output_pdf>
```

Regenerates a PDF from the extracted artifacts and recorded replacements.

## Arguments And Flags

Global:

- `-h`, `--help`: show help.

`analyze`:

- `input_pdf`: PDF to inspect.

`extract`:

- `input_pdf`: source PDF.
- `out_dir`: extraction output directory.

`replace`:

- `extracted_dir`: directory created by `extract`.
- `old_text`: exact original text in one text run.
- `new_text`: replacement text.
- `--run-id RUN_ID`: restrict replacement to one run, for example `p0-r12`.

`regen`:

- `extracted_dir`: directory containing `template.pdf`, `layout.json`, and `text.json`.
- `output_pdf`: regenerated PDF path.

## Notes

- Re-extract after source PDFs or patcher code change; old extraction folders can contain stale offsets or metrics.
- Replacement characters must exist in the embedded/subset font.
- The tool does not reflow paragraphs, resize fonts, edit images, or change table geometry.
