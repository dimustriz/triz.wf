#!/usr/bin/env python3
"""Render extracted methodology items (etl/rules.py output) as Markdown for
human review: grouped by article and kind, verified items first, with quotes.

    python etl/review.py data/rules/pilot.jsonl -o data/rules/pilot.md
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

KIND_TITLES = {
    "concept": "Понятия",
    "principle": "Принципы",
    "rule": "Правила",
    "diagnostic": "Диагностические признаки",
    "procedure": "Процедуры",
}


STANCE_MARKS = {"endorses": "", "criticizes": "❌ *критикует:* ", "reports": "↪ *пересказ:* "}


def render_item(item: dict) -> str:
    mark = STANCE_MARKS.get(item.get("stance", "endorses"), "")
    lines = [f"- {mark}**{item['name']}** — {item['statement']}"]
    if item.get("condition"):
        lines.append(f"  - *Если:* {item['condition']} → *то:* {item.get('action') or '—'}")
    for i, step in enumerate(item.get("steps") or [], 1):
        lines.append(f"  {i}. {step}")
    for q in item["quotes"]:
        lines.append(f"  > «{q}»")
    if not item["verified"]:
        why = item.get("support_reason") or "цитата не найдена в тексте"
        lines.append(f"  - ⚠️ *не прошёл проверку ({item.get('support') or 'quote'}):* {why}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()

    by_article = defaultdict(list)
    titles = {}
    with args.input.open(encoding="utf-8") as fh:
        rows = sorted(map(json.loads, fh), key=lambda r: (r["file"], r["chunk"]))
    for row in rows:
        titles[row["file"]] = row["title"]
        by_article[row["file"]].extend(row["items"])

    all_items = [i for items in by_article.values() for i in items]
    ok = sum(i["verified"] for i in all_items)
    kinds = Counter(i["kind"] for i in all_items)
    stances = Counter(i.get("stance", "endorses") for i in all_items if i["verified"])
    out = [
        f"# Извлечённая методология: {args.input.name}",
        "",
        f"Всего элементов: **{len(all_items)}**, прошли проверку: **{ok}**. "
        + ", ".join(f"{KIND_TITLES[k].lower()}: {n}" for k, n in kinds.most_common()),
        "",
        f"Позиция автора (среди прошедших): утверждает — {stances['endorses']}, "
        f"критикует — {stances['criticizes']}, пересказывает — {stances['reports']}.",
        "",
    ]
    for file, items in by_article.items():
        out += [f"## {titles[file]}", "", f"`{file}`", ""]
        for kind, title in KIND_TITLES.items():
            group = sorted((i for i in items if i["kind"] == kind), key=lambda i: not i["verified"])
            if group:
                out += [f"### {title} ({len(group)})", ""] + [render_item(i) for i in group] + [""]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(out), encoding="utf-8")
    print(f"{len(all_items)} items ({ok} verified) -> {args.output}")


if __name__ == "__main__":
    main()
