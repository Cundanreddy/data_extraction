import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from convert_documents import convert_pdf


class ConvertDocumentsTests(unittest.TestCase):
    def test_convert_pdf_writes_separate_markdown_and_json_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "input"
            pdf_path = input_dir / "nested" / "report.pdf"
            pdf_path.parent.mkdir(parents=True)
            pdf_path.write_bytes(b"%PDF")
            output_dir = root / "output"

            def fake_run(command: list[str], **_kwargs: object) -> object:
                output_path = Path(command[command.index("-o") + 1])
                output_format = command[command.index("--format") + 1]
                content = '{"elements": []}' if output_format == "middle_json" else "parsed document"
                output_path.write_text(content, encoding="utf-8")
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

            with patch("convert_documents.subprocess.run", side_effect=fake_run) as run:
                success = convert_pdf(pdf_path, input_dir, output_dir)

            self.assertTrue(success)
            markdown_path = output_dir / "markdown" / "nested" / "report.md"
            json_path = output_dir / "json" / "nested" / "report.json"
            self.assertEqual(markdown_path.read_text(encoding="utf-8"), "parsed document")
            self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), {"elements": []})
            self.assertEqual(run.call_count, 2)
            markdown_command = run.call_args_list[0].args[0]
            json_command = run.call_args_list[1].args[0]
            self.assertEqual(markdown_command[1], "parse")
            self.assertEqual(markdown_command[-4:], ["--format", "markdown", "--tier", "advanced"])
            self.assertEqual(json_command[-4:], ["--format", "middle_json", "--tier", "advanced"])

    def test_failed_conversion_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "input"
            input_dir.mkdir()
            pdf_path = input_dir / "report.pdf"
            pdf_path.touch()
            failure = type("Result", (), {
                "returncode": 1,
                "stdout": "",
                "stderr": "parse failed",
            })()

            with patch("convert_documents.subprocess.run", return_value=failure):
                self.assertFalse(convert_pdf(pdf_path, input_dir, root / "output"))


if __name__ == "__main__":
    unittest.main()
