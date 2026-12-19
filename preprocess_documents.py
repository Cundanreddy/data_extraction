#!/usr/bin/env python3
"""Conservatively clean MinerU Markdown and middle-JSON outputs.

Usage:
    python preprocess_documents.py /path/to/mineru_output
    python preprocess_documents.py /path/to/mineru_output --output-dir /path/to/processed

The input directory should contain ``markdown/`` and/or ``json/``. Originals
are left unchanged; cleaned files, insurance-analysis artifacts, and a review
report are written separately.
"""

from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any

import insurance_pipeline


CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
FENCE_START = re.compile(r"^\s*(`{3,}|~{3,})")
MARKDOWN_IMAGE = re.compile(r"!\[([^\]\n]*)\]\([^)\n]*\)")
HTML_IMAGE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
IMAGE_BLOCK_TYPES = {"image", "image_body"}
DROP_VALUE = object()
HTML_TABLE = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)
CARET_MARKER = r"(?:\^{3,}|(?<!\^)\^(?!\^))"
CARET_NOTE_PREFIX = re.compile(rf"^(\s*)({CARET_MARKER})\s*(\S.*)$")
HASH_NOTE_PREFIX = re.compile(r"^(\s*)(#{2,})(?!#|\s)(.*)$")
INLINE_CARET_NOTE = re.compile(rf"(?<!\S)({CARET_MARKER})\s*(\S.*)$")
NOTE_MARKER_SUFFIX = re.compile(
    r"(?:\^{3,}|(?<!\^)\^(?![\^0-9{A-Za-z])|#{2,})"
    r"(?=(?:\*\*)?(?:[ \t]*\||[ \t]*$|[ \t]*[,;:.)]))"
)
TITLE_NOISE = re.compile(
    r"\b(?:BROCHURE|PIANO FOLD|PIONO FOLD|BASE|FINAL|V\d+)\b",
    re.IGNORECASE,
)


class TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[dict[str, Any]]] = []
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value or "" for name, value in attrs}
        if tag == "tr":
            self._finish_row()
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = {
                "parts": [],
                "colspan": self._span(attributes.get("colspan")),
                "rowspan": self._span(attributes.get("rowspan")),
            }
        elif self._cell is not None and tag in {"br", "p", "div", "li"}:
            self._cell["parts"].append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"}:
            self._finish_cell()
        elif tag == "tr":
            self._finish_row()
        elif self._cell is not None and tag in {"p", "div", "li"}:
            self._cell["parts"].append("\n")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["parts"].append(data)

    def close(self) -> None:
        super().close()
        self._finish_cell()
        self._finish_row()

    @staticmethod
    def _span(value: str | None) -> int:
        try:
            return max(1, int(value or "1"))
        except ValueError:
            return 1

    def _finish_cell(self) -> None:
        if self._cell is None or self._row is None:
            return
        raw_text = "".join(self._cell.pop("parts"))
        lines = [
            re.sub(r"\s+", " ", line).strip()
            for line in raw_text.splitlines()
        ]
        self._cell["text"] = "<br>".join(line for line in lines if line)
        self._row.append(self._cell)
        self._cell = None

    def _finish_row(self) -> None:
        self._finish_cell()
        if self._row is not None:
            self.rows.append(self._row)
            self._row = None


def _markdown_table(rows: list[list[dict[str, Any]]]) -> str | None:
    if not rows or not any(rows):
        return None

    grid: list[list[str]] = []
    occupied: set[tuple[int, int]] = set()
    for row_index, cells in enumerate(rows):
        while len(grid) <= row_index:
            grid.append([])
        column = 0
        for cell in cells:
            while (row_index, column) in occupied:
                column += 1
            for row_offset in range(cell["rowspan"]):
                target_row = row_index + row_offset
                while len(grid) <= target_row:
                    grid.append([])
                for column_offset in range(cell["colspan"]):
                    target_column = column + column_offset
                    while len(grid[target_row]) <= target_column:
                        grid[target_row].append("")
                    occupied.add((target_row, target_column))
                    if row_offset == 0 and column_offset == 0:
                        grid[target_row][target_column] = cell["text"]
            column += cell["colspan"]

    grid = grid[: len(rows)]
    width = max((len(row) for row in grid), default=0)
    if not width:
        return None

    caption = ""
    if (
        len(rows) > 1
        and width > 1
        and len(rows[0]) == 1
        and rows[0][0]["colspan"] >= width
    ):
        caption = rows[0][0]["text"]
        grid = grid[1:]
    if not grid:
        return f"**{caption}**" if caption else None

    def render_row(row: list[str]) -> str:
        padded = row + [""] * (width - len(row))
        cells = [cell.replace("|", r"\|") for cell in padded[:width]]
        return "| " + " | ".join(cells) + " |"

    markdown_rows = [render_row(row) for row in grid]
    markdown_rows.insert(1, "| " + " | ".join("---" for _ in range(width)) + " |")
    table = "\n".join(markdown_rows)
    if caption:
        return f"**{caption}**\n\n{table}"
    return table


def convert_html_tables(text: str) -> tuple[str, int]:
    """Convert HTML tables to Markdown, leaving fenced code untouched."""
    output: list[str] = []
    outside_lines: list[str] = []
    table_count = 0
    fence_character: str | None = None
    fence_length = 0

    def convert_outside_tables(content: str) -> str:
        nonlocal table_count

        def replace_table(match: re.Match[str]) -> str:
            nonlocal table_count
            parser = TableParser()
            parser.feed(match.group(0))
            parser.close()
            markdown = _markdown_table(parser.rows)
            if markdown is None:
                return match.group(0)
            table_count += 1
            return f"\n\n{markdown}\n\n"

        return HTML_TABLE.sub(replace_table, content)

    for line in text.splitlines(keepends=True):
        fence_match = FENCE_START.match(line)
        if fence_character is not None:
            output.append(line)
            if (
                fence_match
                and fence_match.group(1)[0] == fence_character
                and len(fence_match.group(1)) >= fence_length
            ):
                fence_character = None
                fence_length = 0
            continue
        if fence_match:
            output.append(convert_outside_tables("".join(outside_lines)))
            outside_lines.clear()
            output.append(line)
            fence_character = fence_match.group(1)[0]
            fence_length = len(fence_match.group(1))
        else:
            outside_lines.append(line)

    output.append(convert_outside_tables("".join(outside_lines)))
    return "".join(output), table_count


def normalize_text(text: str) -> tuple[str, int, int]:
    """Apply safe Unicode/whitespace normalization and replace hidden controls."""
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\ufeff", "").replace("\u00a0", " ")
    cleaned, control_count = CONTROL_CHARACTERS.subn(" ", normalized)
    return cleaned, control_count, cleaned.count("\ufffd")


def remove_markdown_images(text: str) -> tuple[str, int]:
    """Remove image embeds outside fenced code blocks, retaining Markdown alt text."""
    lines = text.splitlines(keepends=True)
    if not lines and text:
        lines = [text]
    output: list[str] = []
    image_count = 0
    fence_character: str | None = None
    fence_length = 0

    for line in lines:
        fence_match = FENCE_START.match(line)
        if fence_character is not None:
            output.append(line)
            if (
                fence_match
                and fence_match.group(1)[0] == fence_character
                and len(fence_match.group(1)) >= fence_length
            ):
                fence_character = None
                fence_length = 0
            continue

        if fence_match:
            output.append(line)
            fence_character = fence_match.group(1)[0]
            fence_length = len(fence_match.group(1))
            continue

        line, markdown_count = MARKDOWN_IMAGE.subn(
            lambda match: match.group(1).strip(), line
        )
        line, html_count = HTML_IMAGE.subn("", line)
        image_count += markdown_count + html_count
        output.append(line)

    return "".join(output), image_count


def format_marked_notes(text: str) -> tuple[str, int, int]:
    """Render marked footnote text as subscript and remove its caret/hash markers."""
    output: list[str] = []
    marker_count = 0
    note_count = 0
    fence_character: str | None = None
    fence_length = 0

    for line in text.splitlines(keepends=True):
        fence_match = FENCE_START.match(line)
        if fence_character is not None:
            output.append(line)
            if (
                fence_match
                and fence_match.group(1)[0] == fence_character
                and len(fence_match.group(1)) >= fence_length
            ):
                fence_character = None
                fence_length = 0
            continue
        if fence_match:
            output.append(line)
            fence_character = fence_match.group(1)[0]
            fence_length = len(fence_match.group(1))
            continue

        line_ending = "\n" if line.endswith("\n") else ""
        content = line[:-1] if line_ending else line
        prefix_match = CARET_NOTE_PREFIX.match(content) or HASH_NOTE_PREFIX.match(content)
        if prefix_match:
            indentation, _, note = prefix_match.groups()
            note, removed = NOTE_MARKER_SUFFIX.subn("", note)
            output.append(f"{indentation}<sub>{note.strip()}</sub>{line_ending}")
            marker_count += 1 + removed
            note_count += 1
            continue

        inline_match = INLINE_CARET_NOTE.search(content)
        if inline_match:
            marker_start = inline_match.start(1)
            note, removed = NOTE_MARKER_SUFFIX.subn("", inline_match.group(2))
            content = f"{content[:marker_start]}<sub>{note.strip()}</sub>"
            marker_count += 1 + removed
            note_count += 1

        content, removed = NOTE_MARKER_SUFFIX.subn("", content)
        marker_count += removed
        output.append(content + line_ending)

    return "".join(output), marker_count, note_count


def clean_markdown(text: str) -> tuple[str, int, int, int, int, int, int]:
    """Normalize Markdown without collapsing tables, lists, or fenced code."""
    normalized, control_count, replacement_count = normalize_text(text)
    normalized, images_removed = remove_markdown_images(normalized)
    normalized, tables_converted = convert_html_tables(normalized)
    normalized, note_markers_removed, notes_formatted = format_marked_notes(normalized)
    had_final_newline = normalized.endswith("\n")
    lines = normalized.split("\n")
    if had_final_newline:
        lines.pop()

    output: list[str] = []
    pending_blank_lines: list[str] = []
    fence_character: str | None = None
    fence_length = 0

    for line in lines:
        fence_match = FENCE_START.match(line)
        if fence_character is not None:
            output.extend(pending_blank_lines)
            pending_blank_lines.clear()
            output.append(line)
            if (
                fence_match
                and fence_match.group(1)[0] == fence_character
                and len(fence_match.group(1)) >= fence_length
            ):
                fence_character = None
                fence_length = 0
            continue

        if fence_match:
            output.extend(pending_blank_lines)
            pending_blank_lines.clear()
            output.append(line)
            fence_character = fence_match.group(1)[0]
            fence_length = len(fence_match.group(1))
        elif not line.strip(" \t"):
            if not pending_blank_lines:
                pending_blank_lines.append("")
        else:
            output.extend(pending_blank_lines)
            pending_blank_lines.clear()
            output.append(line)

    output.extend(pending_blank_lines)
    cleaned = "\n".join(output)
    if had_final_newline and not cleaned.endswith("\n"):
        cleaned += "\n"
    return (
        cleaned,
        control_count,
        replacement_count,
        images_removed,
        tables_converted,
        note_markers_removed,
        notes_formatted,
    )


def clean_json_value(value: Any) -> tuple[Any, int, int, int]:
    """Normalize strings and remove image blocks while preserving other JSON data."""
    if isinstance(value, str):
        cleaned, control_count, replacement_count = normalize_text(value)
        return cleaned, control_count, replacement_count, 0
    if (
        isinstance(value, dict)
        and isinstance(value.get("type"), str)
        and value["type"].casefold() in IMAGE_BLOCK_TYPES
    ):
        return DROP_VALUE, 0, 0, 1
    if isinstance(value, list):
        cleaned_items = [clean_json_value(item) for item in value]
        return (
            [item[0] for item in cleaned_items if item[0] is not DROP_VALUE],
            sum(item[1] for item in cleaned_items),
            sum(item[2] for item in cleaned_items),
            sum(item[3] for item in cleaned_items),
        )
    if isinstance(value, dict):
        cleaned_items = {
            key: clean_json_value(item)
            for key, item in value.items()
        }
        return (
            {
                key: item[0]
                for key, item in cleaned_items.items()
                if item[0] is not DROP_VALUE
            },
            sum(item[1] for item in cleaned_items.values()),
            sum(item[2] for item in cleaned_items.values()),
            sum(item[3] for item in cleaned_items.values()),
        )
    return value, 0, 0, 0


def _safe_title(title: str) -> str:
    title = unicodedata.normalize("NFC", title)
    title = TITLE_NOISE.sub(" ", title)
    title = re.sub(
        r"\s*[-–—]?\s*COMPLETE HEALTH INSURANCE PLAN\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    title = re.sub(r"\s+", " ", title).strip(" .-_")
    return title[:150].strip(" .-_").title()


def _fallback_title(stem: str) -> str:
    title = re.sub(r"[_-]+", " ", stem)
    title = re.sub(
        r"\b(?:health|travel|personal accident) insurance product\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )
    title = re.sub(r"\bbrochure\b", " ", title, flags=re.IGNORECASE)
    return _safe_title(title)


def _document_title(json_path: Path | None, fallback_stem: str) -> str:
    if json_path is not None:
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            metadata = data.get("metadata")
            document = metadata.get("document") if isinstance(metadata, dict) else None
            title = document.get("title") if isinstance(document, dict) else None
            if isinstance(title, str):
                safe_title = _safe_title(title)
                if safe_title:
                    return safe_title
    return _fallback_title(fallback_stem)


def _process_file(source: Path, destination: Path, file_format: str) -> dict[str, Any]:
    record: dict[str, Any] = {
        "source": str(source),
        "output": str(destination),
        "format": file_format,
        "title": destination.stem,
        "status": "ok",
    }

    try:
        raw_text = source.read_text(encoding="utf-8")
        record["characters_before"] = len(raw_text)
        if file_format == "markdown":
            (
                cleaned,
                control_count,
                replacement_count,
                images_removed,
                tables_converted,
                note_markers_removed,
                notes_formatted,
            ) = clean_markdown(raw_text)
        else:
            parsed = json.loads(raw_text)
            (
                cleaned_value,
                control_count,
                replacement_count,
                images_removed,
            ) = clean_json_value(parsed)
            cleaned = json.dumps(cleaned_value, ensure_ascii=False, indent=2) + "\n"
            tables_converted = 0
            note_markers_removed = 0
            notes_formatted = 0
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(cleaned, encoding="utf-8", newline="\n")
        record["characters_after"] = len(cleaned)
        record["control_characters_replaced"] = control_count
        record["replacement_characters_found"] = replacement_count
        record["images_removed"] = images_removed
        record["tables_converted"] = tables_converted
        record["note_markers_removed"] = note_markers_removed
        record["notes_formatted"] = notes_formatted
        warnings = []
        if control_count:
            warnings.append(
                f"{control_count} control character(s) replaced with spaces; review source"
            )
        if replacement_count:
            warnings.append(
                f"{replacement_count} Unicode replacement character(s) found; review source"
            )
        record["warnings"] = warnings
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        record["status"] = "error"
        record["error"] = str(error)
        print(f"Failed to preprocess {source}: {error}", file=sys.stderr)

    return record


def preprocess_directory(input_dir: Path, output_dir: Path) -> list[dict[str, Any]]:
    """Clean Markdown and JSON files from the corresponding input subfolders."""
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    source_dirs = {
        name: input_dir / name
        for name in ("markdown", "json")
        if (input_dir / name).is_dir()
    }
    if not source_dirs:
        raise ValueError(f"No markdown/ or json/ subfolder found in {input_dir}")

    for name, source_dir in source_dirs.items():
        target_dir = (output_dir / name).resolve()
        if target_dir == source_dir.resolve() or source_dir.resolve() in target_dir.parents:
            raise ValueError(
                f"Output folder for {name} must not be inside its raw input folder"
            )

    sources_by_format: dict[str, dict[Path, Path]] = {}
    for name, source_dir in source_dirs.items():
        suffix = ".md" if name == "markdown" else ".json"
        sources_by_format[name] = {
            source.relative_to(source_dir).with_suffix(""): source
            for source in sorted(source_dir.rglob(f"*{suffix}"))
            if source.is_file()
        }

    documents = sorted(set().union(*(sources.keys() for sources in sources_by_format.values())))
    used_titles: dict[Path, set[str]] = {}
    records: list[dict[str, Any]] = []
    for document_path in documents:
        json_path = sources_by_format.get("json", {}).get(document_path)
        title = _document_title(json_path, document_path.name)
        used_in_directory = used_titles.setdefault(document_path.parent, set())
        candidate = title
        duplicate_number = 2
        while candidate.casefold() in used_in_directory:
            candidate = f"{title} ({duplicate_number})"
            duplicate_number += 1
        used_in_directory.add(candidate.casefold())

        for name, sources in sources_by_format.items():
            source = sources.get(document_path)
            if source is None:
                continue
            suffix = ".md" if name == "markdown" else ".json"
            destination = output_dir / name / document_path.parent / f"{candidate}{suffix}"
            records.append(_process_file(source, destination, name))

    markdown_root = (output_dir / "markdown").resolve()
    for record in records:
        if record["format"] != "markdown" or record["status"] != "ok":
            continue
        markdown_path = Path(record["output"])
        relative_path = markdown_path.relative_to(markdown_root).with_suffix("")
        insurance_output = output_dir / "insurance" / relative_path
        insurance_report = insurance_pipeline.process(markdown_path, insurance_output)
        record["insurance_pipeline"] = {
            "status": "ok",
            "output_dir": str(insurance_output),
            "validation_report": str(insurance_output / "validation_report.json"),
            "summary": insurance_report["summary"],
            "review_required": insurance_report["review_required"],
        }
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Conservatively clean MinerU Markdown and JSON outputs."
    )
    parser.add_argument(
        "input_folder",
        type=Path,
        help="MinerU output root containing markdown/ and/or json/",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="clean output root (default: <input folder>/processed)",
    )
    args = parser.parse_args(argv)
    input_dir = args.input_folder.expanduser().resolve()
    if not input_dir.is_dir():
        parser.error(f"input folder does not exist or is not a directory: {input_dir}")
    output_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir
        else input_dir / "processed"
    )

    try:
        records = preprocess_directory(input_dir, output_dir)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    report_path = output_dir / "preprocessing_report.json"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(records, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError as error:
        print(f"Failed to write preprocessing report {report_path}: {error}", file=sys.stderr)
        return 1

    succeeded = sum(record["status"] == "ok" for record in records)
    failed = len(records) - succeeded
    flagged = sum(bool(record.get("warnings")) for record in records)
    insurance_records = [
        record for record in records if record.get("insurance_pipeline", {}).get("status") == "ok"
    ]
    print(
        f"Finished: {succeeded}/{len(records)} file(s) cleaned; "
        f"{flagged} flagged for review. Output: {output_dir}"
    )
    print(f"Insurance analysis: {len(insurance_records)} document(s) processed.")
    print(f"Report: {report_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
