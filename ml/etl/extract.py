#!/usr/bin/env python3
"""ETL: extract TRIZ articles from a local mirror of triz.org.ua.

The mirror stores pages as legacy Windows-1251 XHTML. This script:

1. Walks a source tree and finds all ``.html`` / ``.htm`` pages.
2. Decodes them to UTF-8 (UTF-8 first, Windows-1251 fallback).
3. Strips navigation/chrome (header, scripts, styles, metadata block).
4. Extracts the article title and body text with paragraph-ish structure.
5. Writes one JSON object per page to a JSONL file for downstream
   segmentation / dataset generation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bs4 import BeautifulSoup

HTML_EXTS = {".html", ".htm"}

EXCLUDE_NAMES = {"blank.htm", "blank.html"}
EXCLUDE_SUBSTRINGS = ("/galleria/",)


def is_junk(relative: str) -> bool:
    """Skip gallery plugin demos and empty scaffold pages."""
    rel = relative.replace("\\", "/")
    if rel.startswith("posters/"):
        return True
    if any(sub in rel for sub in EXCLUDE_SUBSTRINGS):
        return True
    name = Path(relative).name.lower()
    if name.startswith("~$"):
        return True
    return name in EXCLUDE_NAMES or "_blank" in name


def read_text(path: Path) -> str:
    """Decode a page to text, tolerating mixed encodings."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")


def section_of(relative: str) -> str:
    parts = Path(relative).parts
    if len(parts) > 1 and parts[0] in ("data", "works", "enc"):
        return parts[0]
    return "root"


def clean(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(["script", "style", "noscript"]):
        tag.decompose()


def extract(soup: BeautifulSoup, relative: str) -> dict:
    content = soup.find("div", id="content") or soup.body or soup
    clean(content)

    meta_text = ""
    metastuff = content.find("ul", id="metastuff")
    if metastuff:
        meta_text = metastuff.get_text(" ", strip=True)
        metastuff.decompose()

    h1 = content.find("h1")
    title = h1.get_text(" ", strip=True) if h1 else ""

    text = content.get_text("\n", strip=True)
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    # The title is usually the first rendered line inside #content.
    if title and lines and lines[0] == title:
        lines = lines[1:]
    body = "\n".join(lines).strip()

    return {
        "file": relative,
        "section": section_of(relative),
        "title": title,
        "meta": meta_text,
        "text": body,
        "chars": len(body),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to the triz.org.ua mirror")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("data/articles.jsonl"),
        help="Output JSONL path (default: data/articles.jsonl)",
    )
    parser.add_argument(
        "--min-chars",
        type=int,
        default=0,
        help="Skip pages whose body text is shorter than this",
    )
    args = parser.parse_args()

    files = sorted(
        f for f in args.source.rglob("*") if f.suffix.lower() in HTML_EXTS
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)

    written = 0
    skipped = 0
    with args.output.open("w", encoding="utf-8") as out:
        for f in files:
            relative = str(f.relative_to(args.source))
            if is_junk(relative):
                skipped += 1
                continue
            try:
                soup = BeautifulSoup(read_text(f), "lxml")
            except Exception as exc:  # noqa: BLE001 - log and continue
                skipped += 1
                print(f"skip {relative}: {exc}", file=sys.stderr)
                continue

            record = extract(soup, relative)
            if record["chars"] < args.min_chars:
                skipped += 1
                continue

            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1

    print(f"wrote {written} records -> {args.output} ({skipped} skipped)")


if __name__ == "__main__":
    main()
