#!/usr/bin/env python3
"""Stamp local JS/CSS references in every HTML page with a content hash (?v=…).

On the custom domain Cloudflare's browser cache TTL (4 h) overrides the
no-cache rules in _headers for static assets, so browsers keep stale JS/CSS.
A changed file gets a new URL and is fetched at once. Run before deploying:

    python stamp.py && npx wrangler pages deploy . --project-name=triz-wf --branch=production
"""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REF = re.compile(r'((?:src|href)=")(/[^"?#]+\.(?:js|css))(?:\?v=[0-9a-f]+)?(")')


def stamp(match: re.Match) -> str:
    path = ROOT / match.group(2).lstrip("/")
    if not path.is_file():
        return match.group(0)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    return f"{match.group(1)}{match.group(2)}?v={digest}{match.group(3)}"


def main() -> None:
    for html in sorted(ROOT.rglob("*.html")):
        if any(part.startswith(".") or part == "node_modules" for part in html.relative_to(ROOT).parts):
            continue
        text = html.read_text(encoding="utf-8")
        new = REF.sub(stamp, text)
        if new != text:
            html.write_text(new, encoding="utf-8")
            print(f"stamped {html.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
