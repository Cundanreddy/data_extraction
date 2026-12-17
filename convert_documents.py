#!/usr/bin/env python3
"""Convert every PDF in a folder to Markdown and JSON with MinerU Kit.

Usage:
    python convert_documents.py /path/to/pdfs
    python convert_documents.py /path/to/pdfs --output-dir /path/to/output

The output root contains separate ``markdown`` and ``json`` folders.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys


def convert_pdf(pdf_path: Path, input_dir: Path, output_dir: Path) -> bool:
    relative_path = pdf_path.relative_to(input_dir)
    successful = True

    for output_folder, suffix, format_name, mineru_format in (
        ("markdown", ".md", "Markdown", "markdown"),
        ("json", ".json", "JSON", "middle_json"),
    ):
        output_path = (output_dir / output_folder / relative_path).with_suffix(suffix)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            "mineru-kit",
            "parse",
            str(pdf_path),
            "-o",
            str(output_path),
            "--format",
            mineru_format,
            "--tier",
            "advanced",
        ]

        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True)
        except OSError as error:
            print(f"Failed to run MinerU Kit for {pdf_path}: {error}", file=sys.stderr)
            return False

        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
            print(f"Failed to convert {pdf_path} to {format_name}: {detail}", file=sys.stderr)
            successful = False
        elif not output_path.is_file():
            print(
                f"MinerU Kit completed without creating expected output: {output_path}",
                file=sys.stderr,
            )
            successful = False
        else:
            print(f"Created {output_path}")

    return successful


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert all PDFs in a folder to Markdown and JSON."
    )
    parser.add_argument("input_folder", type=Path, help="folder containing PDF documents")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="output root (default: <input folder>/mineru_output)",
    )
    args = parser.parse_args(argv)

    input_dir = args.input_folder.expanduser().resolve()
    if not input_dir.is_dir():
        parser.error(f"input folder does not exist or is not a directory: {input_dir}")

    output_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir
        else input_dir / "mineru_output"
    )
    pdf_paths = sorted(
        path
        for path in input_dir.rglob("*")
        if path.is_file()
        and path.suffix.lower() == ".pdf"
        and not (input_dir in output_dir.parents and output_dir in path.parents)
    )
    if not pdf_paths:
        print(f"No PDF documents found in {input_dir}", file=sys.stderr)
        return 1

    print(f"Found {len(pdf_paths)} PDF document(s) in {input_dir}")
    failures = sum(not convert_pdf(path, input_dir, output_dir) for path in pdf_paths)
    print(
        f"Finished: {len(pdf_paths) - failures}/{len(pdf_paths)} document(s) converted. "
        f"Output: {output_dir}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
