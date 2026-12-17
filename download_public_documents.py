#!/usr/bin/env python3
"""Download documents linked directly from a company's public webpage."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
import mimetypes
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen


USER_AGENT = "data-extraction-public-document-downloader/1.0"
TIMEOUT_SECONDS = 30
MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_BYTES = 100 * 1024 * 1024
DOCUMENT_EXTENSIONS = {
    ".csv",
    ".doc",
    ".docx",
    ".odp",
    ".ods",
    ".odt",
    ".pdf",
    ".ppt",
    ".pptx",
    ".rtf",
    ".txt",
    ".xls",
    ".xlsx",
    ".xml",
    ".zip",
}
PAGE_EXTENSIONS = {".htm", ".html"}
DOCUMENT_HINTS = re.compile(
    r"\b(download|document|disclosure|form|report|pdf)\b",
    re.IGNORECASE,
)
DISCLOSURE_TITLE = re.compile(
    r"\b(disclosures?|downloads?|documents?|home|publications?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DocumentLink:
    url: str
    label: str
    download_attribute: bool = False


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.site_name = ""
        self.base_href: str | None = None
        self.links: list[tuple[str, str, bool]] = []
        self._title_parts: list[str] = []
        self._inside_title = False
        self._anchor: tuple[str, bool, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): value or "" for key, value in attrs}
        if tag == "title":
            self._title_parts = []
            self._inside_title = True
        elif tag == "meta":
            property_name = attributes.get("property", "").lower()
            name = attributes.get("name", "").lower()
            if property_name == "og:site_name" or name == "application-name":
                self.site_name = attributes.get("content", "").strip()
        elif tag == "base" and attributes.get("href"):
            self.base_href = attributes["href"]
        elif tag == "a" and attributes.get("href"):
            label = attributes.get("title") or attributes.get("aria-label") or ""
            self._anchor = (attributes["href"], bool(attributes.get("download")), [label])
        elif tag in {"area", "embed", "iframe"}:
            href = attributes.get("href") or attributes.get("src")
            if href:
                label = attributes.get("title") or attributes.get("aria-label") or ""
                self.links.append((href, label, tag == "embed"))
        elif tag == "object" and attributes.get("data"):
            label = attributes.get("title") or attributes.get("aria-label") or ""
            self.links.append((attributes["data"], label, True))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._inside_title:
            self.title = " ".join(" ".join(self._title_parts).split())
            self._title_parts = []
            self._inside_title = False
        elif tag == "a" and self._anchor is not None:
            href, is_download, parts = self._anchor
            self.links.append((href, " ".join(" ".join(parts).split()), is_download))
            self._anchor = None

    def handle_data(self, data: str) -> None:
        if self._inside_title:
            self._title_parts.append(data)
        if self._anchor is not None:
            self._anchor[2].append(data)


def parse_page(page_url: str, html: str) -> tuple[str, list[DocumentLink]]:
    parser = PageParser()
    parser.feed(html)
    parser.close()

    base_url = urljoin(page_url, parser.base_href) if parser.base_href else page_url
    documents: list[DocumentLink] = []
    seen: set[str] = set()

    for href, label, has_download_attribute in parser.links:
        resolved_url = urldefrag(urljoin(base_url, href))[0]
        parts = urlsplit(resolved_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            continue
        if resolved_url == urldefrag(page_url)[0] or resolved_url in seen:
            continue

        suffix = Path(unquote(parts.path)).suffix.lower()
        hinted = has_download_attribute or bool(DOCUMENT_HINTS.search(label))
        if suffix in PAGE_EXTENSIONS:
            continue
        if suffix not in DOCUMENT_EXTENSIONS and not hinted:
            continue

        seen.add(resolved_url)
        documents.append(DocumentLink(resolved_url, label, has_download_attribute))

    company = infer_company(parser.site_name, parser.title, page_url)
    return company, documents


def infer_company(site_name: str, title: str, page_url: str) -> str:
    if site_name.strip():
        return site_name.strip()

    title_parts = [
        part.strip()
        for part in re.split(r"\s*(?:\||–|—| - )\s*", title)
        if part.strip()
    ]
    for part in title_parts:
        if not DISCLOSURE_TITLE.search(part):
            return part

    hostname = (urlsplit(page_url).hostname or "company").lower()
    hostname = re.sub(r"^www\d*\.", "", hostname)
    return hostname.split(".", maxsplit=1)[0].replace("-", " ").strip() or "company"


def company_directory_name(company: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")
    return slug or "company"


def safe_filename(name: str) -> str:
    name = unquote(name).replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:180] or "document"


def response_filename(response: object, url: str) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    message = Message()
    if disposition:
        message["Content-Disposition"] = disposition
    filename = message.get_filename()
    if not filename:
        filename = Path(unquote(urlsplit(url).path)).name
    return safe_filename(filename or "document")


def mime_extension(content_type: str) -> str:
    normalized = content_type.split(";", maxsplit=1)[0].strip().lower()
    extension = mimetypes.guess_extension(normalized) or ""
    return ".jpg" if extension == ".jpe" else extension


def is_document_response(content_type: str, filename: str, disposition: str) -> bool:
    normalized = content_type.split(";", maxsplit=1)[0].strip().lower()
    if normalized in {"text/html", "application/xhtml+xml"}:
        return False
    if normalized in {
        "application/octet-stream",
        "application/pdf",
        "application/rtf",
        "application/msword",
        "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint",
        "application/vnd.ms-word",
        "application/vnd.oasis.opendocument.presentation",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "text/csv",
        "text/rtf",
        "text/xml",
    }:
        return True
    suffix = Path(filename).suffix.lower()
    if normalized == "text/plain":
        return suffix in {".txt", ".csv", ".xml", ".rtf"}
    if suffix in DOCUMENT_EXTENSIONS:
        return not normalized or normalized.startswith("application/")
    return disposition.lower().startswith("attachment")


def unique_destination(directory: Path, filename: str, reserved: set[str]) -> Path:
    path = Path(filename)
    stem, suffix = path.stem, path.suffix
    candidate = filename
    counter = 2
    while candidate.casefold() in reserved:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    reserved.add(candidate.casefold())
    return directory / candidate


def download_document(link: DocumentLink, directory: Path, reserved: set[str]) -> Path | None:
    request = Request(link.url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        content_type = response.headers.get("Content-Type", "")
        disposition = response.headers.get("Content-Disposition", "")
        filename = response_filename(response, link.url)
        if not is_document_response(content_type, filename, disposition):
            return None

        if not Path(filename).suffix:
            filename += mime_extension(content_type) or ".bin"
        destination = unique_destination(directory, filename, reserved)

        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                size = 0
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_DOCUMENT_BYTES:
                        raise ValueError(
                            f"document exceeds the {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB limit"
                        )
                    temporary.write(chunk)
            os.replace(temporary_path, destination)
            return destination
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def fetch_page(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError("URL must use http or https and include a hostname")
    if parts.username or parts.password:
        raise ValueError("URLs containing usernames or passwords are not supported")

    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type.lower():
            raise ValueError(f"URL did not return an HTML page (Content-Type: {content_type or 'unknown'})")
        body = response.read(MAX_PAGE_BYTES + 1)
        if len(body) > MAX_PAGE_BYTES:
            raise ValueError(f"page exceeds the {MAX_PAGE_BYTES // (1024 * 1024)} MB limit")
        charset = response.headers.get_content_charset() or "utf-8"
        return body.decode(charset, errors="replace"), response.geturl()


def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(
        description="Download publicly linked documents from a company's webpage."
    )
    argument_parser.add_argument("url", help="URL of the webpage listing the documents")
    argument_parser.add_argument(
        "--company",
        help="company name to use instead of the name inferred from the page",
    )
    argument_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="root directory for company folders (default: ./data)",
    )
    args = argument_parser.parse_args(argv)

    try:
        html, page_url = fetch_page(args.url)
        inferred_company, links = parse_page(page_url, html)
        company = args.company or inferred_company
        output_directory = args.output_dir / company_directory_name(company)
    except (HTTPError, URLError, OSError, ValueError) as error:
        print(f"Error: {error}")
        return 1

    if not links:
        print(f"No document links found on {args.url}")
        return 1

    output_directory.mkdir(parents=True, exist_ok=True)
    reserved: set[str] = set()
    downloaded = 0
    failures = 0
    for link in links:
        try:
            saved_path = download_document(link, output_directory, reserved)
        except (HTTPError, URLError, OSError, ValueError) as error:
            failures += 1
            print(f"Failed: {link.url} ({error})")
            continue
        if saved_path is None:
            print(f"Skipped non-document response: {link.url}")
            continue
        downloaded += 1
        print(f"Downloaded: {saved_path}")

    print(f"Finished: {downloaded} document(s) saved in {output_directory}")
    return 1 if downloaded == 0 or failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
