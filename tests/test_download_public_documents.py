import io
from email.message import Message
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from download_public_documents import (
    DocumentLink,
    company_directory_name,
    download_document,
    infer_company,
    parse_page,
)


class FakeResponse:
    def __init__(self, body: bytes, content_type: str, disposition: str = "") -> None:
        self._stream = io.BytesIO(body)
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        if disposition:
            self.headers["Content-Disposition"] = disposition

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self._stream.close()

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)


class DownloadPublicDocumentsTests(unittest.TestCase):
    def test_parse_page_finds_documents_and_company_name(self) -> None:
        page = """
            <html>
              <head>
                <meta property="og:site_name" content="Care Health Insurance">
                <title>Public Disclosures</title>
              </head>
              <body>
                <a href="/files/report.pdf?version=1">Annual report</a>
                <a href="/download?id=23" download>Get document</a>
                <a href="/about.html">About</a>
                <a href="javascript:void(0)">Download</a>
                <a href="/files/report.pdf?version=1#page=2">Duplicate</a>
              </body>
            </html>
        """

        company, links = parse_page("https://example.test/disclosures", page)

        self.assertEqual(company, "Care Health Insurance")
        self.assertEqual(
            [link.url for link in links],
            [
                "https://example.test/files/report.pdf?version=1",
                "https://example.test/download?id=23",
            ],
        )
        self.assertEqual(company_directory_name(company), "care-health-insurance")
        self.assertEqual(
            infer_company("", "Public Disclosures | Care Health Insurance", "https://example.test"),
            "Care Health Insurance",
        )

    def test_download_accepts_document_response_and_uses_header_filename(self) -> None:
        response = FakeResponse(
            b"%PDF-1.7 sample",
            "application/pdf",
            "attachment; filename*=UTF-8''annual%20report.pdf",
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch("download_public_documents.urlopen", return_value=response) as open_url:
                destination = download_document(
                    DocumentLink("https://example.test/download?id=1", "Annual report"),
                    Path(temporary_directory),
                    set(),
                )

            self.assertIsNotNone(destination)
            self.assertEqual(destination.name, "annual report.pdf")
            self.assertEqual(destination.read_bytes(), b"%PDF-1.7 sample")
            self.assertEqual(open_url.call_args.args[0].full_url, "https://example.test/download?id=1")

    def test_download_skips_html_error_page(self) -> None:
        response = FakeResponse(b"<html>not found</html>", "text/html")
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch("download_public_documents.urlopen", return_value=response):
                destination = download_document(
                    DocumentLink("https://example.test/missing.pdf", "Missing PDF"),
                    Path(temporary_directory),
                    set(),
                )

            self.assertIsNone(destination)
            self.assertEqual(list(Path(temporary_directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
