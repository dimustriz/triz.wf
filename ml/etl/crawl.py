#!/usr/bin/env python3
"""Mirror triz.org.ua (or any static site) into a local directory.

Breadth-first crawl from the site's index pages, following ``href``/``src``
links that stay on the same host. Files are saved byte-for-byte (the site
uses legacy Windows-1251), so the result can be diffed against the git
mirror and fed to ``etl/extract.py``.

    python etl/crawl.py data/site --docs-only --seeds-from ~/repos/triz.org.ua
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

BASE = "https://triz.org.ua/"
SEEDS = ["index.htm", "enc.htm", "socium.htm", "ariz.htm", "theory.htm", "etc.htm", "replies.htm", "public.htm"]
PARSE_EXTS = {".htm", ".html", ""}
DOC_EXTS = PARSE_EXTS | {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".rtf", ".txt"}
LINK_RE = re.compile(rb"""(?:href|src)\s*=\s*["']?([^"'\s>#]+)""", re.I)


def local_path(root: Path, url: str) -> Path:
    path = unquote(urlsplit(url).path).lstrip("/") or "index.htm"
    if path.endswith("/"):
        path += "index.htm"
    return root / path


MISSING = b""  # sentinel for 404; None means the fetch failed


def fetch(url: str, retries: int = 3) -> bytes | None:
    url = quote(url, safe=":/?&=%~+")
    err: Exception | None = None
    for attempt in range(retries):
        try:
            with urlopen(Request(url, headers={"User-Agent": "triz-wf-mirror/1.0"}), timeout=60) as resp:
                return resp.read()
        except HTTPError as exc:
            if exc.code == 404:
                return MISSING
            err = exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            err = exc
        time.sleep(2 ** attempt)
    print(f"fail {url}: {err}", file=sys.stderr)
    return None


def canonical(link: str, host: str) -> str | None:
    """One URL per file: https, no www., no query/fragment; None if off-site."""
    parts = urlsplit(link)
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if parts.scheme not in ("http", "https") or netloc != host:
        return None
    path = parts.path or "/"
    if path == "/":
        path = "/index.htm"
    return parts._replace(scheme="https", netloc=host, path=path, query="", fragment="").geturl()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path, help="Directory to write the mirror into")
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--delay", type=float, default=0.2, help="Pause between request batches, seconds")
    parser.add_argument("--workers", type=int, default=4, help="Parallel requests (keep small: shared host)")
    parser.add_argument("--docs-only", action="store_true", help="Skip images, CSS, JS — fetch only pages and documents")
    parser.add_argument(
        "--seeds-from",
        type=Path,
        help="Also try every file path found in this local mirror (catches pages with no inbound links)",
    )
    args = parser.parse_args()

    host = re.sub(r"^www\.", "", urlsplit(args.base).netloc.lower())
    seeds = list(SEEDS)
    if args.seeds_from:
        seeds += sorted(
            str(f.relative_to(args.seeds_from)).replace("\\", "/")
            for f in args.seeds_from.rglob("*")
            if f.is_file() and ".git" not in f.parts
            and (not args.docs_only or f.suffix.lower() in DOC_EXTS)
        )
    queue = deque()
    seen = set()
    for s in seeds:
        url = canonical(urljoin(args.base, s), host)
        if url and url not in seen:
            seen.add(url)
            queue.append(url)
    saved = missing = failed = 0

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        while queue:
            batch = [queue.popleft() for _ in range(min(args.workers, len(queue)))]
            for url, data in zip(batch, pool.map(fetch, batch)):
                if data is None:
                    failed += 1
                    print(f"FAIL {url}", flush=True)
                    continue
                if data is MISSING:
                    missing += 1
                    print(f"404  {url}", flush=True)
                    continue
                dest = local_path(args.root, url)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                saved += 1

                if Path(urlsplit(url).path).suffix.lower() not in PARSE_EXTS:
                    continue
                for raw in LINK_RE.findall(data):
                    try:
                        href = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        href = raw.decode("cp1251", errors="replace")
                    link = canonical(urljoin(url, href.strip()), host)
                    if link is None or link in seen:
                        continue
                    if args.docs_only and Path(urlsplit(link).path).suffix.lower() not in DOC_EXTS:
                        continue
                    seen.add(link)
                    queue.append(link)
            time.sleep(args.delay)

    print(f"saved {saved} files, {missing} missing (404), {failed} failed -> {args.root}")


if __name__ == "__main__":
    main()
