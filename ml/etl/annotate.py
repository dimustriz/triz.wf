#!/usr/bin/env python3
"""Build a human-annotation sheet from extracted items and score it back.

    # 1. sample N verified items with source context into a Markdown sheet
    python etl/annotate.py sample data/rules/pilot2.jsonl -o data/rules/eval_sheet.md -n 40 --criticizes 10
    # 2. the reviewer writes a code after "Оценка:" for every item
    # 3. score the filled sheet
    python etl/annotate.py score data/rules/eval_sheet.md

Codes: В — верно; П — позиция автора искажена; Н — смысл искажён или
неверен; М — верно, но мелочь (не нужно для метода).
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

CODES = {"В": "верно", "П": "позиция искажена", "Н": "смысл искажён", "М": "мелочь"}
CONTEXT = 500


def find_context(text: str, quote: str) -> str:
    flat = re.sub(r"\s+", " ", text)
    probe = re.split(r"…|\.\.\.", quote)[0].strip()[:40]
    pos = flat.lower().replace("ё", "е").find(re.sub(r"\s+", " ", probe).lower().replace("ё", "е"))
    if pos < 0:
        return "(контекст не найден)"
    start, end = max(0, pos - CONTEXT), min(len(flat), pos + len(probe) + CONTEXT)
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def sample(args) -> None:
    articles = {}
    with args.articles.open(encoding="utf-8") as fh:
        for rec in map(json.loads, fh):
            articles[rec["file"]] = rec["text"]
    pool = []
    with args.input.open(encoding="utf-8") as fh:
        for row in map(json.loads, fh):
            for n, item in enumerate(row["items"]):
                if item["verified"]:
                    pool.append((f"{row['file']}#{row['chunk']}#{n}", row["title"], item))
    rng = random.Random(args.seed)
    rng.shuffle(pool)
    crit = [p for p in pool if p[2].get("stance") == "criticizes"][: args.criticizes]
    rest = [p for p in pool if p[2].get("stance") != "criticizes"][: args.n - len(crit)]
    picked = rest + crit
    rng.shuffle(picked)

    out = [
        f"# Оценка извлечения: {args.input.name}",
        "",
        "Для каждого пункта впишите после «Оценка:» одну букву:",
        "",
        *[f"- **{c}** — {d}" for c, d in CODES.items()],
        "",
        "Можно добавить комментарий после буквы. Судите по контексту ниже,",
        "открывать статью не нужно.",
        "",
    ]
    for k, (key, title, item) in enumerate(picked, 1):
        out += [
            "---",
            "",
            f"## {k}. {item['name']}",
            f"<!-- id: {key} -->",
            "",
            f"*{title}* · тип: {item['kind']} · позиция автора: **{item.get('stance', '—')}**",
            "",
            f"**Извлечено:** {item['statement']}",
        ]
        if item.get("condition"):
            out.append(f"\n*Если:* {item['condition']} → *то:* {item.get('action') or '—'}")
        for i, step in enumerate(item.get("steps") or [], 1):
            out.append(f"{i}. {step}")
        out += ["", "**Контекст в статье:**", "", f"> {find_context(articles[key.split('#')[0]], item['quotes'][0])}", "", "Оценка: ", ""]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(out), encoding="utf-8")
    print(f"{len(picked)} items -> {args.output}")


def score(args) -> None:
    marks = re.findall(r"^Оценка:[ \t]*(\S*)", args.sheet.read_text(encoding="utf-8"), flags=re.M)
    codes = [m[0].upper() if m else "" for m in marks]
    filled = [c for c in codes if c in CODES]
    counts = Counter(filled)
    print(f"оценено {len(filled)} из {len(codes)}")
    for c, d in CODES.items():
        n = counts[c]
        print(f"  {c} {d:<18} {n:>3}  {n / max(len(filled), 1):.0%}")
    if filled:
        ok = counts["В"] + counts["М"]
        print(f"точность (В+М): {ok / len(filled):.0%}; полезных (В): {counts['В'] / len(filled):.0%}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("input", type=Path)
    s.add_argument("-o", "--output", type=Path, required=True)
    s.add_argument("-n", type=int, default=40)
    s.add_argument("--criticizes", type=int, default=10, help="How many of N to draw from stance=criticizes")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--articles", type=Path, default=Path("data/articles.jsonl"))
    s.set_defaults(func=sample)
    c = sub.add_parser("score")
    c.add_argument("sheet", type=Path)
    c.set_defaults(func=score)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
