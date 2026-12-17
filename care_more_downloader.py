"""Download Care Health Insurance policy wordings, customer information sheets
and withdrawn/older-version wordings by reading each page's own PDF links.

Usage:  pip install requests
        python care_more_downloader.py
Output: ./care_docs/<category>/*.pdf  and  ./care_docs/manifest.csv
Re-running skips files already downloaded.
"""
import csv
import html
import pathlib
import re
import time
import urllib.parse

import requests

SITE = "https://www.careinsurance.com/"
PAGES = {
    "policy_wordings": SITE + "other-downloads.html",
    "customer_info_sheets": SITE + "customer-information-sheet.html",
    "withdrawn_or_older": SITE + "modified-or-withdrawn-product.html",
    "proposal_forms": SITE + "health-insurance-proposal-forms.html",
    # Add more pages the same way, e.g.:
    # "claim_forms": SITE + "health-insurance-claim-forms.html",
}
OUT = pathlib.Path("care_docs")
DELAY_SECONDS = 2

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
PAGE_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
PDF_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "application/pdf,application/octet-stream,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": SITE,
}

# href values that point at a PDF under download_center (query string, e.g. ?rv=..., is dropped)
HREF_RE = re.compile(r"""href\s*=\s*["']([^"']*download_center/[^"']*\.pdf)""", re.I)


def extract_pdf_urls(page_html: str, page_url: str) -> list[str]:
    urls, seen = [], set()
    for raw in HREF_RE.findall(page_html):
        href = html.unescape(raw).strip()
        full = urllib.parse.urljoin(page_url, href)
        parts = urllib.parse.urlsplit(full)
        path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/()&-_.,~")
        clean = urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))
        if clean not in seen:
            seen.add(clean)
            urls.append(clean)
    return urls


def safe_name(url: str) -> str:
    stem = urllib.parse.unquote(url.rsplit("/", 1)[-1])
    if stem.lower().endswith(".pdf"):
        stem = stem[:-4]
    stem = stem.replace("&", "and").replace("–", "-").replace("˚", "deg")
    return re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_") + ".pdf"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "pages").mkdir(exist_ok=True)
    rows = []
    for category, page_url in PAGES.items():
        folder = OUT / category
        folder.mkdir(exist_ok=True)
        # Offline mode: a page saved from your browser takes priority over fetching it.
        local = OUT / "pages" / f"{category}.html"
        if local.exists():
            page_html = local.read_text(encoding="utf-8", errors="ignore")
            print(f"{category}: reading saved page {local}")
        else:
            try:
                resp = requests.get(page_url, headers=PAGE_HEADERS, timeout=60)
                resp.raise_for_status()
                page_html = resp.text
                time.sleep(DELAY_SECONDS)
            except requests.RequestException as e:
                print(f"!! {category}: could not load {page_url}: {e}")
                print(f"   Open that page in your browser, press Ctrl+S, choose "
                      f"'Webpage, HTML only', and save it as:\n   {local.resolve()}\n"
                      f"   then run this script again.")
                continue
        urls = extract_pdf_urls(page_html, page_url)
        print(f"{category}: found {len(urls)} PDF links")
        for i, url in enumerate(urls, 1):
            path = folder / safe_name(url)
            status = "skipped (exists)"
            if not path.exists():
                try:
                    r = requests.get(url, headers=PDF_HEADERS, timeout=60)
                    if r.ok and r.content[:4] == b"%PDF":
                        path.write_bytes(r.content)
                        status = f"ok ({len(r.content)} bytes)"
                    else:
                        status = f"failed (HTTP {r.status_code})"
                except requests.RequestException as e:
                    status = f"error ({e})"
                time.sleep(DELAY_SECONDS)
            print(f"  [{i}/{len(urls)}] {path.name}: {status}")
            rows.append({"category": category, "file": path.name, "url": url, "status": status})

    with open(OUT / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["category", "file", "url", "status"])
        w.writeheader()
        w.writerows(rows)
    print(f"Done. Files and manifest.csv are in {OUT.resolve()}")


if __name__ == "__main__":
    main()