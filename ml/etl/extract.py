#!/usr/bin/env python3
"""ETL: extract TRIZ articles from a local mirror of triz.org.ua.

The mirror stores pages as legacy Windows-1251 XHTML. This script:

1. Walks a source tree and finds all ``.html`` / ``.htm`` pages and
   ``.pdf`` / ``.pptx`` attachments (titled by their link text).
2. Decodes them to UTF-8 (UTF-8 first, Windows-1251 fallback).
3. Strips navigation/chrome (header, scripts, styles, metadata block).
4. Extracts the article title and body text with paragraph-ish structure.
5. Writes one JSON object per page to a JSONL file for downstream
   segmentation / dataset generation.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

from bs4 import BeautifulSoup

HTML_EXTS = {".html", ".htm"}
DOC_EXTS = {".pdf", ".pptx"}

EXCLUDE_NAMES = {"blank.htm", "blank.html"}

# Texts by other people that the author published on his site as important
# sources. Kept for context (RAG), but they are not the author's methodology.
OTHER_AUTHORS = {
    "works/ws66.html",  # «История винтовки»
    "works/ws70.html",  # С. Смирнов
    "works/ws71.html",  # А. А. Абрамзон
    "works/ws72.html",  # Н. Н. Матвиенко
    "works/ws86.html",  # Геннадий Горелик
    "works/ws97.html",  # А. В. Лимаренко
    "data/w98.html",  # А. Молдавер, аннотация к «Анатомии сюжета»
    "data/w102.html",  # А. Молдавер, ответ на отзыв автора (w101)
}
EXCLUDE_SUBSTRINGS = ("/galleria/",)


def is_junk(relative: str) -> bool:
    """Skip everything that is not the author's own article.

    - top-level pages (index.htm, enc.htm, theory.htm, …) are section indexes;
    - guests/ holds other people's publications, pr/ press releases;
    - posters/, tmp*/: gallery demos and unpublished drafts;
    - Word lock files and empty scaffold pages.
    """
    rel = relative.replace("\\", "/")
    if "/" not in rel:
        return True
    if rel.startswith(("posters/", "tmp/", "tmp1/", "guests/", "pr/")):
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
    title = " ".join(h1.get_text(" ", strip=True).split()) if h1 else ""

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


def doc_text(path: Path) -> str:
    """Plain text of a PDF or PPTX attachment."""
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    with zipfile.ZipFile(path) as z:
        slides = sorted(
            (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.search(r"\d+", n).group()),
        )
        paras = []
        for name in slides:
            xml = z.read(name).decode("utf-8")
            for p in re.findall(r"<a:p>.*?</a:p>", xml, flags=re.S):
                line = "".join(re.findall(r"<a:t>([^<]*)</a:t>", p)).strip()
                if line:
                    paras.append(line)
        return "\n".join(paras)


def link_titles(source: Path) -> dict:
    """Map attachment paths to their link text on the top-level index pages."""
    titles = {}
    for page in source.glob("*.htm*"):
        soup = BeautifulSoup(read_text(page), "lxml")
        for a in soup.find_all("a", href=True):
            if Path(a["href"]).suffix.lower() in DOC_EXTS:
                titles.setdefault(a["href"], a.get_text(" ", strip=True))
    return titles


def doc_record(path: Path, relative: str, titles: dict) -> dict:
    lines = [ln.strip() for ln in doc_text(path).split("\n") if ln.strip()]
    body = "\n".join(lines)
    return {
        "file": relative,
        "section": section_of(relative),
        "title": titles.get(relative, path.stem),
        "meta": "",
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
        f for f in args.source.rglob("*") if f.suffix.lower() in HTML_EXTS | DOC_EXTS
    )
    titles = link_titles(args.source)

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
                if f.suffix.lower() in DOC_EXTS:
                    record = doc_record(f, relative, titles)
                else:
                    record = extract(BeautifulSoup(read_text(f), "lxml"), relative)
            except Exception as exc:  # noqa: BLE001 - log and continue
                skipped += 1
                print(f"skip {relative}: {exc}", file=sys.stderr)
                continue

            record["author"] = "other" if relative.replace("\\", "/") in OTHER_AUTHORS else "self"
            if record["chars"] < args.min_chars:
                skipped += 1
                continue

            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1

    print(f"wrote {written} records -> {args.output} ({skipped} skipped)")


if __name__ == "__main__":
    main()
