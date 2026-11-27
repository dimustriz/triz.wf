#!/usr/bin/env python3
"""Blind human check of the cross experiment (eval/cross.py).

LLM judges agree with each other in under half of the outcomes, so a person
is the reference. `make` samples pairs of answers stratified by working model
and method pair, shows them on triz.wf/lab/blind.html in random order with
the formatting evened out (no method, no model, no telltale headings), and
keeps the key locally. `score` compares the person's picks with the judges.

    python eval/make_blind.py make
    python eval/make_blind.py score picks.json     # JSON from the page's «Скопировать оценки»
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cross import DATA, MODELS, outcome, read  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402

PAIRS = [("A", "Б"), ("A", "В"), ("Б", "В")]
KEY = DATA / "blind_key.json"


def tidy(final: str) -> str:
    """Even out formatting so the answer's model or method cannot be told by style."""
    lines = []
    for line in final.splitlines():
        if re.fullmatch(r"\s*([-*_]\s*){3,}", line) or re.fullmatch(r"\W*ИТОГ\W*", line):
            continue
        line = re.sub(r"^\s*#+\s*", "", line)
        line = re.sub(r"^\W*ИТОГ\W*\s*", "", line) if not lines else line
        lines.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def make(args) -> None:
    answers = {(a["id"], a["model_key"], a["method"]): a["final"] for a in read(DATA / "answers.jsonl")}
    judged = {(v["id"], v["model_key"], tuple(sorted(v["pair"]))) for v in read(DATA / "verdicts.jsonl")}
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    rng = random.Random(args.seed)
    used = defaultdict(int)
    picked = []
    for k, (x, y) in itertools.product(MODELS, PAIRS):
        pool = [sid for sid in sorted(situations)
                if (sid, k, x) in answers and (sid, k, y) in answers and (sid, k, tuple(sorted((x, y)))) in judged]
        rng.shuffle(pool)
        pool.sort(key=lambda sid: used[sid])  # prefer situations not shown yet
        for sid in pool[: args.per_cell]:
            used[sid] += 1
            first, second = (x, y) if rng.random() < 0.5 else (y, x)
            picked.append((sid, k, first, second))
    rng.shuffle(picked)

    tr = translate_all([situations[sid] for sid in {p[0] for p in picked}], Path("data/eval/translations.json"))
    page, key = [], {}
    for n, (sid, k, first, second) in enumerate(picked, 1):
        pid = f"p{n:02d}"
        s = situations[sid]
        key[pid] = {"id": sid, "model_key": k, "first": first, "second": second, "mode": s["mode"]}
        page.append({"pid": pid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "a1": tidy(answers[(sid, k, first)]), "a2": tidy(answers[(sid, k, second)])})
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "blind.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} pairs ({sum(1 for v in used.values() if v)} situations) -> {WEB / 'blind.json'}; key -> {KEY}")


def score(args) -> None:
    key = json.loads(KEY.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    by = defaultdict(list)
    for v in read(DATA / "verdicts.jsonl"):
        by[(v["id"], v["model_key"], v["judge_key"], tuple(sorted(v["pair"])))].append(v)
    agree = defaultdict(lambda: [0, 0])
    effect = defaultdict(lambda: [0, 0, 0, 0])  # x wins, y wins, tie, both useless
    for pid, p in picks.items():
        k = key[pid]
        x, y = sorted((k["first"], k["second"]))
        pick = p.get("pick")
        if pick not in ("1", "2", "tie", "bad"):
            continue
        human = {"1": k["first"], "2": k["second"]}.get(pick)
        effect[(k["model_key"], x, y)][[x, y].index(human) if human else (2 if pick == "tie" else 3)] += 1
        h = 1 if human == x else -1 if human == y else 0
        for (sid, mk, j, pair), two in by.items():
            if sid == k["id"] and mk == k["model_key"] and pair == (x, y) and len(two) == 2:
                agree[j][0] += outcome(two, "overall", x, y) == h
                agree[j][1] += 1
    lines = ["# Слепая ручная оценка против судей-нейросетей", "",
             f"Оценено пар: {sum(sum(v) for v in effect.values())}.", "",
             "## Совпадение исхода с судьёй (победа X / победа Y / ничья)", ""]
    lines += [f"- {j}: {a}/{n} = {a / n:.0%}" for j, (a, n) in sorted(agree.items())]
    lines += ["", "## Ваши исходы по моделям", "", "| Модель | Пара X–Y | X | Y | равно | оба бесполезны |",
              "|---|---|---|---|---|---|"]
    lines += [f"| {m} | {x}–{y} | {c[0]} | {c[1]} | {c[2]} | {c[3]} |" for (m, x, y), c in sorted(effect.items())]
    out = DATA / "blind_score.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--per-cell", type=int, default=3, help="Pairs per (working model, method pair)")
    m.add_argument("--seed", type=int, default=7)
    s = sub.add_parser("score")
    s.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"make": make, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
