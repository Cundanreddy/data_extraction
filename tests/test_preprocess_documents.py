import json
from pathlib import Path
import tempfile
import unittest

from preprocess_documents import (
    clean_json_value,
    clean_markdown,
    convert_html_tables,
    format_marked_notes,
    preprocess_directory,
)


class PreprocessDocumentsTests(unittest.TestCase):
    def test_markdown_cleanup_preserves_tables_and_code(self) -> None:
        source = (
            "\ufeff# Title\r\n\r\n\r\n\r\n| A  | B |\r\n|---|---|\r\n"
            "| 1 | 2 |\r\n\r\n```\r\n  keep   spacing  \r\n\r\n\r\n```\r\n"
            "![Policy illustration](data:image/webp;base64,abc)\r\n"
            "```md\r\n![keep in code](image.png)\r\n```\r\nsu\x1fper"
        )

        (
            cleaned,
            control_count,
            replacement_count,
            images_removed,
            tables_converted,
            _,
            _,
        ) = clean_markdown(source)

        self.assertIn("| A  | B |", cleaned)
        self.assertIn("  keep   spacing  ", cleaned)
        self.assertIn("```\n  keep   spacing  \n\n\n```", cleaned)
        self.assertIn("![keep in code](image.png)", cleaned)
        self.assertNotIn("data:image/webp", cleaned)
        self.assertIn("su per", cleaned)
        self.assertEqual(control_count, 1)
        self.assertEqual(replacement_count, 0)
        self.assertEqual(images_removed, 1)
        self.assertEqual(tables_converted, 0)
        self.assertNotIn("\r", cleaned)

    def test_html_tables_convert_to_markdown_and_respect_spans(self) -> None:
        source = (
            "Benefits\n"
            "<table><tr><th>Plan</th><th>Basic</th><th>Plus</th></tr>"
            '<tr><td rowspan="2">Premium</td><td colspan="2">₹5 L &amp; ₹10 L</td></tr>'
            "<tr><td>Yes</td><td>No</td></tr></table>\n"
            "```html\n<table><tr><td>leave</td></tr></table>\n```\n"
        )

        cleaned, count = convert_html_tables(source)

        self.assertEqual(count, 1)
        self.assertIn(
            "| Plan | Basic | Plus |\n| --- | --- | --- |\n"
            "| Premium | ₹5 L & ₹10 L |  |\n|  | Yes | No |",
            cleaned,
        )
        self.assertIn("<table><tr><td>leave</td></tr></table>", cleaned)

    def test_full_width_first_row_becomes_table_caption(self) -> None:
        source = (
            '<table><tr><td colspan="2">Waiting Periods</td></tr>'
            "<tr><td>Initial</td><td>30 days</td></tr></table>"
        )

        cleaned, _, _, _, count, _, _ = clean_markdown(source)

        self.assertEqual(count, 1)
        self.assertIn(
            "**Waiting Periods**\n\n| Initial | 30 days |\n| --- | --- |",
            cleaned,
        )

    def test_marked_footnotes_are_small_and_heading_markers_are_preserved(self) -> None:
        source = (
            "^^^Available if the policy continues for 3 days.^^^\n"
            "##Optional benefit details##\n"
            "## Real heading##\n"
            "Domiciliary Hospitalisation^^^\n"
            "| Benefit## | Coverage^^^ |\n"
            "```md\n^^^leave this example^^^\n##not a note##\n```\n"
        )

        cleaned, markers_removed, notes_formatted = format_marked_notes(source)

        self.assertIn(
            "<sub>Available if the policy continues for 3 days.</sub>",
            cleaned,
        )
        self.assertIn("<sub>Optional benefit details</sub>", cleaned)
        self.assertIn("## Real heading\n", cleaned)
        self.assertIn("Domiciliary Hospitalisation\n", cleaned)
        self.assertIn("| Benefit | Coverage |", cleaned)
        self.assertIn("^^^leave this example^^^", cleaned)
        self.assertIn("##not a note##", cleaned)
        self.assertEqual(markers_removed, 8)
        self.assertEqual(notes_formatted, 2)

    def test_single_caret_footnotes_are_formatted_without_changing_exponents(self) -> None:
        source = (
            "^Available on payment of additional premium.\n"
            "Optional Benefit^\n"
            "| Care Shield^ | Coverage | \n"
            "# Other Plans are available. ^This is an optional benefit.\n"
            "The $1^{st}$ renewal and $days^5$ remain unchanged.\n"
        )

        cleaned, markers_removed, notes_formatted = format_marked_notes(source)

        self.assertIn(
            "<sub>Available on payment of additional premium.</sub>",
            cleaned,
        )
        self.assertIn("Optional Benefit\n", cleaned)
        self.assertIn("| Care Shield | Coverage |", cleaned)
        self.assertIn(
            "# Other Plans are available. <sub>This is an optional benefit.</sub>",
            cleaned,
        )
        self.assertIn("$1^{st}$", cleaned)
        self.assertIn("$days^5$", cleaned)
        self.assertEqual(markers_removed, 4)
        self.assertEqual(notes_formatted, 2)

    def test_json_cleanup_recurses_without_changing_structure(self) -> None:
        source = {
            "pages": [{
                "blocks": [
                    {"type": "image", "content": [{"type": "image_body", "content": "decoration"}]},
                    {"type": "text", "content": [{"text": "a\u00a0b\x1fc"}]},
                    {"type": "image_caption", "content": [{"text": "Chart 1: benefits"}]},
                ]
            }],
            "page_idx": 2,
            "replacement": "\ufffd",
        }

        cleaned, control_count, replacement_count, images_removed = clean_json_value(source)

        self.assertEqual(
            cleaned["pages"][0]["blocks"][0]["content"][0]["text"],
            "a b c",
        )
        self.assertEqual(cleaned["pages"][0]["blocks"][1]["type"], "image_caption")
        self.assertEqual(cleaned["page_idx"], 2)
        self.assertEqual(cleaned["replacement"], "\ufffd")
        self.assertEqual(control_count, 1)
        self.assertEqual(replacement_count, 1)
        self.assertEqual(images_removed, 1)

    def test_directory_writes_mirrored_outputs_and_preserves_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "mineru_output"
            markdown_source = input_dir / "markdown" / "nested" / "report.md"
            json_source = input_dir / "json" / "nested" / "report.json"
            markdown_source.parent.mkdir(parents=True)
            json_source.parent.mkdir(parents=True)
            markdown_source.write_text(
                "# Report\n\n\n\nText\u00a0here\n\n"
                "| Benefit | Limit |\n| --- | --- |\n| Room | Single |\n",
                encoding="utf-8",
            )
            json_source.write_text(
                json.dumps({"pages": [{"text": "A\u00a0B"}]}), encoding="utf-8"
            )
            raw_markdown = markdown_source.read_bytes()
            raw_json = json_source.read_bytes()

            records = preprocess_directory(input_dir, input_dir / "processed")

            clean_markdown = input_dir / "processed" / "markdown" / "nested" / "Report.md"
            clean_json = input_dir / "processed" / "json" / "nested" / "Report.json"
            insurance_dir = input_dir / "processed" / "insurance" / "nested" / "Report"
            self.assertEqual(len(records), 2)
            self.assertIn("# Report\n\nText here", clean_markdown.read_text(encoding="utf-8"))
            self.assertEqual(
                json.loads(clean_json.read_text(encoding="utf-8")),
                {"pages": [{"text": "A B"}]},
            )
            structured_document = json.loads(
                (insurance_dir / "document.json").read_text(encoding="utf-8")
            )
            self.assertEqual(structured_document["title"], "Report")
            self.assertEqual(len(structured_document["tables"]), 1)
            self.assertEqual(
                structured_document["tables"][0]["rows"][1],
                ["Room", "Single"],
            )
            self.assertTrue((insurance_dir / "chunks.jsonl").is_file())
            self.assertTrue((insurance_dir / "tables.json").is_file())
            self.assertTrue((insurance_dir / "validation_report.json").is_file())
            markdown_record = next(record for record in records if record["format"] == "markdown")
            self.assertEqual(markdown_record["insurance_pipeline"]["status"], "ok")
            self.assertEqual(
                markdown_record["insurance_pipeline"]["summary"]["sections"],
                len(structured_document["sections"]),
            )
            self.assertEqual(markdown_source.read_bytes(), raw_markdown)
            self.assertEqual(json_source.read_bytes(), raw_json)

    def test_directory_names_outputs_from_metadata_title_and_disambiguates_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "mineru_output"
            for stem in ("care-advantage-source", "duplicate-source"):
                (input_dir / "markdown").mkdir(parents=True, exist_ok=True)
                (input_dir / "json").mkdir(parents=True, exist_ok=True)
                (input_dir / "markdown" / f"{stem}.md").write_text(
                    f"# {stem}\n", encoding="utf-8"
                )
                (input_dir / "json" / f"{stem}.json").write_text(
                    json.dumps(
                        {
                            "metadata": {
                                "document": {
                                    "title": "CARE ADVANTAGE BASE BROCHURE PIANO FOLD"
                                }
                            },
                            "pages": [],
                        }
                    ),
                    encoding="utf-8",
                )

            records = preprocess_directory(input_dir, input_dir / "processed")
            markdown_dir = input_dir / "processed" / "markdown"
            json_dir = input_dir / "processed" / "json"

            self.assertEqual(len(records), 4)
            self.assertTrue((markdown_dir / "Care Advantage.md").is_file())
            self.assertTrue((json_dir / "Care Advantage.json").is_file())
            self.assertTrue((markdown_dir / "Care Advantage (2).md").is_file())
            self.assertTrue((json_dir / "Care Advantage (2).json").is_file())
            self.assertTrue(
                (input_dir / "processed" / "insurance" / "Care Advantage" / "document.json").is_file()
            )
            self.assertTrue(
                (input_dir / "processed" / "insurance" / "Care Advantage (2)" / "document.json").is_file()
            )


if __name__ == "__main__":
    unittest.main()
