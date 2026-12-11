"""Download the UBL Insurers policy wordings (candidate dataset).

Usage:
    python scripts/download_dataset.py --out data/ubl
    python scripts/download_dataset.py --url https://ublinsurers.com/media/policy-wordings

The instructor-approved snapshot should be placed under ``data/ubl`` and mounted
into the containers via the existing ``./data:/data`` volume.  A small,
internally consistent sample corpus is shipped in ``data/sample`` so the system
can be demonstrated and evaluated without internet access.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

PDF_RE = re.compile(r"""href=["']([^"']+?\.pdf(?:\?[^"']*)?)["']""", re.IGNORECASE)
SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(url: str, index: int) -> str:
    name = Path(urlparse(url).path).name or f"policy_{index}.pdf"
    name = SAFE_RE.sub("_", name).strip("._") or f"policy_{index}.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return f"{index:03d}_{name}"


def fetch(client: httpx.Client, url: str, attempts: int = 3) -> httpx.Response:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url)
            response.raise_for_status()
            return response
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            print(f"  retry {attempt}/{attempts} for {url}: {type(exc).__name__}")
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"failed to fetch {url}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://ublinsurers.com/media/policy-wordings")
    parser.add_argument("--out", default="data/ubl")
    parser.add_argument("--limit", type=int, default=0, help="maximum PDFs to download (0 = all)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "RAGOps-course-project/1.0 (+educational use)"}

    with httpx.Client(timeout=60.0, follow_redirects=True, headers=headers) as client:
        try:
            page = fetch(client, args.url)
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: could not load the policy index page: {exc}", file=sys.stderr)
            print("Use the bundled sample corpus in data/sample instead.", file=sys.stderr)
            return 1

        links = []
        seen = set()
        for match in PDF_RE.finditer(page.text):
            absolute = urljoin(args.url, match.group(1))
            if absolute not in seen:
                seen.add(absolute)
                links.append(absolute)

        if args.limit:
            links = links[: args.limit]
        if not links:
            print("No PDF links found on the page. The site layout may have changed.", file=sys.stderr)
            return 1

        manifest = []
        print(f"Found {len(links)} PDF link(s) on {args.url}")
        for index, link in enumerate(links, start=1):
            filename = safe_filename(link, index)
            destination = out_dir / filename
            if args.dry_run:
                print(f"[dry-run] {link} -> {destination}")
                continue
            try:
                print(f"[{index}/{len(links)}] downloading {link}")
                response = fetch(client, link)
                destination.write_bytes(response.content)
                manifest.append(
                    {
                        "url": link,
                        "file": str(destination),
                        "bytes": len(response.content),
                        "downloaded_at": time.time(),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                print(f"  FAILED: {exc}", file=sys.stderr)
                manifest.append({"url": link, "file": str(destination), "error": str(exc)})

        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"Saved {len(manifest)} entries to {out_dir / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
