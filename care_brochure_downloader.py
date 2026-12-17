"""Download all Care Health Insurance brochures and prospectuses.

Source page: https://www.careinsurance.com/health-insurance-brochure.html
Usage:  pip install requests
        python care_brochure_downloader.py
Output: ./care_brochures/*.pdf  and  ./care_brochures/manifest.csv
Re-running skips files already downloaded.
"""
import csv
import pathlib
import re
import time
import urllib.parse

import requests

BASE = "https://cms.careinsurance.com/cms/public/uploads/download_center/"
OUT = pathlib.Path("care_brochures")
DELAY_SECONDS = 2
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/pdf,application/octet-stream,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.careinsurance.com/health-insurance-brochure.html",
}

STEMS = [
    "care----prospectus-cum-sales-literature",
    "en-ultimate-care---prospectus-cum-sales-literature",
    "en-ultimate-care---brochure",
    "ultimate-joy---prospectus-cum-sales-literature",
    "ultimate-joy---brochure",
    "explore-(travel-insurance-product)---brochure",
    "secure-plus---brochure",
    "special-care----prospectus-cum-sales-literature",
    "ultimate-care---prospectus-cum-sales-literature",
    "ultimate-care---brochure",
    "care-advanced---prospectus-cum-sales-literature",
    "supreme-enhance---prospectus-cum-sales-literature",
    "supreme-enhance---brochure",
    "care-advantage-with-add-on-protect-plus-&-care-shield-brochure",
    "extra-care---prospectus-cum-sales-literature",
    "surrogacy-and-oocyte-care---prospectus-cum-sales-literature",
    "student-explore-health-unlimited---brochure",
    "explore-advantage---prospectus-cum-sales-literature",
    "protect-plus---prospectus-cum-sales-literature",
    "explore-(travel-insurance-product)---prospectus-cum-sales-literature",
    "student-explore-health-unlimited---prospectus-cum-sales-literature",
    "care-supreme---brochure",
    "care-saksham---prospectus-cum-sales-literature",
    "care-classic-with-add-on-protect-plus-&-care-shield-add-on-–-brochure",
    "instant-care---prospectus-cum-sales-literature",
    "care-opd---prospectus-cum-sales-literature",
    "care-supreme---prospectus-cum-sales-literature",
    "senior-health-advantage---brochure",
    "senior-health-advantage--prospectus-cum-sales-literature",
    "assure---brochure",
    "care-classic---(health-insurance-product)-brochure",
    "care-classic---(health-insurance-product)-prospectus-cum-sales-literature",
    "super-mediclaim---brochure",
    "student-explore-(travel-insurance-product)---brochure",
    "secure-(personal-accident-insurance-product)---brochure",
    "enhance-(top-up-insurance-product)---brochure",
    "care-plus-(health-insurance-product)---brochure",
    "care-heart-(health-insurance-product)---brochure",
    "care-freedom-(health-insurance-product)---brochure",
    "care-(health-insurance-product)---brochure",
    "care-advantage-(health-insurance-product)---brochure",
    "care-plus--(health-insurance-product)---prospectus-cum-sales-literature",
    "care-(health-insurance-product)--prospectus-cum-sales-literature",
    "corona-kavach-policy-chi--(health-insurance-product)-prospectus-cum-sales-literature",
    "care-advantage-(health-insurance-product)--prospectus-cum-sales-literature",
    "arogya-sanjeevani-policy---(health-insurance-product)--prospectus",
    "saral-suraksha-bima---chi-(personal-accident-product)---prospectus-cum-sales-literature",
    "care-shield-add-on---prospectus-cum-sales-literature",
    "student-explore-(travel-insurance-product)---prospectus-cum-sales-literature",
    "assure-(critical-illness-product)---prospectus-cum-sales-literature",
    "super-mediclaim---prospectus-cum-sales-literature",
    "secure-(personal-accident-product)---prospectus-cum-sales-literature",
    "enhance-(top-up-insurance-product)--prospectus-cum-sales-literature",
    "domestic-staff-insurance-add-on---prospectus-cum-sales-literature",
    "care-heart-(health-insurance-product)---prospectus-cum-sales-literature",
    "care-freedom-(health-insurance-product)---prospectus-cum-sales-literature",
]


def safe_name(stem: str) -> str:
    name = stem.replace("&", "and").replace("–", "-")
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name) + ".pdf"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    rows = []
    for i, stem in enumerate(STEMS, 1):
        url = BASE + urllib.parse.quote(stem, safe="()&-") + ".pdf"
        path = OUT / safe_name(stem)
        status = "skipped (exists)"
        if not path.exists():
            try:
                r = requests.get(url, headers=HEADERS, timeout=60)
                if r.ok and r.content[:4] == b"%PDF":
                    path.write_bytes(r.content)
                    status = f"ok ({len(r.content)} bytes)"
                else:
                    status = f"failed (HTTP {r.status_code})"
            except requests.RequestException as e:
                status = f"error ({e})"
            time.sleep(DELAY_SECONDS)
        print(f"[{i}/{len(STEMS)}] {path.name}: {status}")
        rows.append({"file": path.name, "url": url, "status": status})

    with open(OUT / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "url", "status"])
        w.writeheader()
        w.writerows(rows)
    print(f"Done. Files and manifest.csv are in {OUT.resolve()}")


if __name__ == "__main__":
    main()
