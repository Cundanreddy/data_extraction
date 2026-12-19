#!/usr/bin/env python3
"""Normalize MinerU Markdown into structured insurance-document artifacts.

The pipeline deliberately does not invent page numbers or repair ambiguous facts.
It preserves source text, records normalization actions, and flags issues for review.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    excerpt: str = ""


class TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            value = clean_text("".join(self._cell))
            self._row.append(value)
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if self._row:
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._table:
                self.tables.append(self._table)
            self._table = None


def clean_text(value: str) -> str:
    value = html.unescape(value).replace("\u00a0", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    return value.strip()


def normalize_currency(text: str, actions: list[dict[str, str]]) -> str:
    # MinerU rendered rupee glyphs as a backtick in this brochure. Only convert
    # a backtick directly before a digit; other Markdown code delimiters survive.
    pattern = re.compile(r"`(?=\s*\d)")
    count = len(pattern.findall(text))
    if count:
        text = pattern.sub("₹", text)
        # MinerU sometimes escapes the original backtick as \`; remove that
        # now-redundant Markdown escape only when it sits directly before ₹.
        text = re.sub(r"\\(?=₹)", "", text)
        actions.append({"action": "currency_marker_normalized", "count": str(count),
                        "rule": "backtick immediately before a numeric amount -> ₹; redundant escape removed; review amounts"})
    return text


def parse_html_tables(text: str) -> tuple[str, list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    parser = TableParser()
    pattern = re.compile(r"<table\b.*?</table>", re.I | re.S)
    matches = list(pattern.finditer(text))
    for idx, match in enumerate(matches, 1):
        p = TableParser()
        p.feed(match.group(0))
        rows = p.tables[0] if p.tables else []
        tables.append({"table_id": f"html_table_{idx}", "source_format": "html",
                       "rows": rows, "page": None})
    for idx, match in reversed(list(enumerate(matches, 1))):
        text = text[:match.start()] + f"\n<!-- TABLE_EXTRACTED_{idx} -->\n" + text[match.end():]
    return text, tables


def parse_pipe_tables(lines: list[str], start_id: int) -> tuple[list[str], list[dict[str, Any]]]:
    out: list[str] = []
    tables: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and re.match(r"\s*\|?\s*:?-{3,}", lines[i + 1]):
            raw_rows: list[list[str]] = []
            while i < len(lines) and "|" in lines[i]:
                row = [clean_text(x) for x in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c or "-") for c in row):
                    raw_rows.append(row)
                i += 1
            tables.append({"table_id": f"pipe_table_{start_id + len(tables)}", "source_format": "markdown",
                           "rows": raw_rows, "page": None})
            out.append(f"<!-- TABLE_EXTRACTED_{start_id + len(tables) - 1} -->")
        else:
            out.append(lines[i])
            i += 1
    return out, tables


def split_sections(text: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current = {"section_id": "section_000", "title": "Document introduction", "level": 0,
               "content": [], "page_start": None, "page_end": None}
    for line in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if m:
            if current["content"] or not sections:
                current["content"] = "\n".join(current["content"]).strip()
                sections.append(current)
            level, title = len(m.group(1)), clean_text(m.group(2))
            current = {"section_id": f"section_{len(sections):03d}", "title": title,
                       "level": level, "content": [], "page_start": None, "page_end": None}
        else:
            current["content"].append(line)
    if current["content"] or not sections:
        current["content"] = "\n".join(current["content"]).strip()
        sections.append(current)
    return [s for s in sections if s["content"] or s["title"] != "Document introduction"]


def make_chunks(sections: list[dict[str, Any]], max_chars: int = 1800, overlap: int = 180) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for section in sections:
        content = section["content"]
        if not content:
            continue
        # Prefer paragraph boundaries; long paragraphs are split by character window.
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
        current = ""
        pieces: list[str] = []
        for para in paragraphs:
            if len(para) > max_chars:
                if current:
                    pieces.append(current); current = ""
                pos = 0
                while pos < len(para):
                    pieces.append(para[pos:pos + max_chars])
                    pos += max_chars - overlap
            elif len(current) + len(para) + 2 <= max_chars:
                current = f"{current}\n\n{para}" if current else para
            else:
                pieces.append(current); current = para
        if current:
            pieces.append(current)
        for j, piece in enumerate(pieces, 1):
            chunks.append({"chunk_id": f"{section['section_id']}_chunk_{j:02d}",
                           "document_id": None, "section_id": section["section_id"],
                           "section_title": section["title"], "text": piece,
                           "page_start": None, "page_end": None,
                           "source_file": None, "metadata": {"source_page_mapping": "unavailable_from_markdown"}})
    return chunks


def validate(text: str, tables: list[dict[str, Any]], sections: list[dict[str, Any]]) -> list[Issue]:
    issues: list[Issue] = []
    table_text = " ".join(cell for table in tables for row in table["rows"] for cell in row)
    corpus = text + " " + table_text
    if re.search(r"`\s*\d", corpus):
        issues.append(Issue("warning", "currency_marker_suspect", "Backtick followed by a number remains; inspect currency symbols."))
    if re.search(r"5\s*years\s*Floater", corpus, re.I):
        issues.append(Issue("high", "merged_entry_age_cells", "Individual and Floater entry-age values appear fused in extracted text.",
                            "Individual : 5 yearsFloater : 91 Days"))
    if re.search(r"Zone\s*1.*Zone\s*2.*Zone\s*3", corpus, re.I | re.S):
        issues.append(Issue("warning", "pricing_zone_compaction", "Pricing-zone values may be concatenated; verify each zone against the PDF."))
    if "PERMANENT EXCLUSIONS" in corpus.upper() and not re.search(r"detailed set of exclusions|policy wordings", corpus, re.I):
        issues.append(Issue("high", "exclusions_footnote_missing", "Permanent exclusions section lacks the detailed policy-wording disclaimer found in many brochures."))
    if not tables:
        issues.append(Issue("warning", "no_tables_detected", "No tables were parsed from the Markdown."))
    for table in tables:
        widths = {len(row) for row in table["rows"]}
        if len(widths) > 1:
            issues.append(Issue("warning", "inconsistent_table_width", f"{table['table_id']} has rows with inconsistent column counts."))
        if any(not cell for row in table["rows"] for cell in row):
            issues.append(Issue("warning", "empty_table_cell", f"{table['table_id']} contains empty cells."))
    if not sections:
        issues.append(Issue("high", "no_sections", "No Markdown headings/sections were detected."))
    if not re.search(r"(?m)^<!--\s*page\s*[:=]", text, re.I):
        issues.append(Issue("info", "page_mapping_unavailable", "No explicit page markers found. Page references are null, not inferred."))
    return issues


def process(input_md: Path, output_dir: Path, source_pdf: Path | None = None,
            max_chars: int = 1800, overlap: int = 180) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    raw = input_md.read_text(encoding="utf-8", errors="replace")
    actions: list[dict[str, str]] = []
    normalized = normalize_currency(raw, actions)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")

    # Extract HTML tables before converting the remaining text into sections.
    normalized, html_tables = parse_html_tables(normalized)
    lines, pipe_tables = parse_pipe_tables(normalized.splitlines(), len(html_tables) + 1)
    normalized = "\n".join(lines)
    tables = html_tables + pipe_tables

    # Preserve original extracted text separately; normalized markdown remains loss-aware.
    sections = split_sections(normalized)
    doc_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", input_md.stem).strip("_").lower()
    chunks = make_chunks(sections, max_chars=max_chars, overlap=overlap)
    for chunk in chunks:
        chunk["document_id"] = doc_id
        chunk["source_file"] = input_md.name

    for i, table in enumerate(tables, 1):
        table["document_id"] = doc_id
        table["source_file"] = input_md.name
        table["table_index"] = i

    issues = validate(normalized, tables, sections)
    source_hash = hashlib.sha256(input_md.read_bytes()).hexdigest()
    page_count = None
    if source_pdf and source_pdf.exists():
        try:
            from pypdf import PdfReader
            page_count = len(PdfReader(str(source_pdf)).pages)
        except Exception as exc:
            issues.append(Issue("warning", "pdf_page_count_unavailable", f"Could not read PDF page count: {exc}"))

    document = {
        "document_id": doc_id,
        "title": input_md.stem.replace("_", " ").replace("-", " "),
        "document_type": "insurance_brochure",
        "source_markdown": input_md.name,
        "source_pdf": source_pdf.name if source_pdf else None,
        "source_sha256": source_hash,
        "processed_at_utc": datetime.now(timezone.utc).isoformat(),
        "page_count": page_count,
        "page_mapping_status": "not_available_in_mineru_markdown",
        "normalization_actions": actions,
        "sections": sections,
        "tables": tables,
    }
    (output_dir / "document.json").write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "document.md").write_text(normalized.strip() + "\n", encoding="utf-8")
    (output_dir / "tables.json").write_text(json.dumps(tables, ensure_ascii=False, indent=2), encoding="utf-8")
    with (output_dir / "chunks.jsonl").open("w", encoding="utf-8") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    report = {
        "document_id": doc_id,
        "source_file": input_md.name,
        "source_pdf": source_pdf.name if source_pdf else None,
        "summary": {"sections": len(sections), "tables": len(tables), "chunks": len(chunks),
                    "normalization_actions": len(actions), "issues": len(issues), "pdf_page_count": page_count},
        "issues": [asdict(issue) for issue in issues],
        "review_required": any(x.severity in ("high", "warning") for x in issues),
        "notes": ["This is extraction QA, not a policy interpretation or coverage determination.",
                  "Verify amounts, waiting periods, exclusions, conditions and footnotes against the source PDF.",
                  "Page numbers are not assigned unless MinerU output contains explicit page markers."],
    }
    (output_dir / "validation_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "page_mapping.json").write_text(json.dumps({"status": "unavailable", "reason": "No page markers in source Markdown", "mappings": []}, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Post-process MinerU Markdown for insurance documents")
    parser.add_argument("input_md", type=Path, help="MinerU-generated Markdown file")
    parser.add_argument("--pdf", type=Path, default=None, help="Optional original PDF, used for metadata/page count only")
    parser.add_argument("--output", type=Path, default=Path("output/document"), help="Output directory")
    parser.add_argument("--max-chars", type=int, default=1800)
    parser.add_argument("--overlap", type=int, default=180)
    args = parser.parse_args()
    if not args.input_md.is_file():
        parser.error(f"Input Markdown not found: {args.input_md}")
    report = process(args.input_md, args.output, args.pdf, args.max_chars, args.overlap)
    print(json.dumps(report["summary"], indent=2))
    print(f"Validation report: {args.output / 'validation_report.json'}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
