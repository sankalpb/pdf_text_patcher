from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .extract import analyze_pdf, extract_pdf
from .pdf_core import PdfPatchError
from .regen import regenerate
from .replace import replace_text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pdf-text-patcher")
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze", help="Summarize PDF elements.")
    analyze.add_argument("input_pdf", type=Path)

    extract = sub.add_parser("extract", help="Extract template, layout, and text JSON.")
    extract.add_argument("input_pdf", type=Path)
    extract.add_argument("out_dir", type=Path)

    replace = sub.add_parser("replace", help="Set an exact single-run text replacement.")
    replace.add_argument("extracted_dir", type=Path)
    replace.add_argument("old_text")
    replace.add_argument("new_text")
    replace.add_argument("--run-id")

    regen = sub.add_parser("regen", help="Regenerate a PDF from extracted artifacts.")
    regen.add_argument("extracted_dir", type=Path)
    regen.add_argument("output_pdf", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "analyze":
            print(json.dumps(analyze_pdf(args.input_pdf), indent=2))
        elif args.command == "extract":
            extract_pdf(args.input_pdf, args.out_dir)
            print(f"Extracted to {args.out_dir}")
        elif args.command == "replace":
            replace_text(args.extracted_dir, args.old_text, args.new_text, run_id=args.run_id)
            print("Replacement recorded")
        elif args.command == "regen":
            regenerate(args.extracted_dir, args.output_pdf)
            print(f"Wrote {args.output_pdf}")
    except (PdfPatchError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0
