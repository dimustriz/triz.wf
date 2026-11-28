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
KEY2 = DATA / "blind2_key.json"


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


def make2(args) -> None:
    """Second set: cheap vs expensive model (no method), and 9B plain vs 9B fine-tuned on method В."""
    cross = {(a["id"], a["model_key"], a["method"]): a["final"] for a in read(DATA / "answers.jsonl")}
    nine = {(r["id"], r["method"]): r for r in read(Path("data/eval/test_answers.jsonl"))}
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    rng = random.Random(args.seed)
    ids = sorted(situations)
    rng.shuffle(ids)
    shown = {v["id"] for v in json.loads(KEY.read_text(encoding="utf-8")).values()} if KEY.exists() else set()
    ids.sort(key=lambda sid: sid in shown)  # prefer situations not seen in the first set
    items = []  # (sid, kind, label1, text1, label2, text2)
    for expensive, n in (("claude", 8), ("gpt", 7)):
        for sid in [i for i in ids if (i, "deepseek", "A") in cross and (i, expensive, "A") in cross
                    and i not in {x[0] for x in items}][:n]:
            items.append((sid, "models", "deepseek", cross[(sid, "deepseek", "A")], expensive, cross[(sid, expensive, "A")]))
    ok = lambda r: r and r["final"] != r["answer"].strip()  # noqa: E731  (has an ИТОГ)
    for sid in [i for i in ids if ok(nine.get((i, "0"))) and ok(nine.get((i, "В-ft")))
                and i not in {x[0] for x in items}][: args.ft]:
        items.append((sid, "ft", "9B", nine[(sid, "0")]["final"], "9B-В-ft", nine[(sid, "В-ft")]["final"]))
    rng.shuffle(items)

    tr = translate_all([situations[sid] for sid in {x[0] for x in items}], Path("data/eval/translations.json"))
    page, key = [], {}
    for n, (sid, kind, l1, t1, l2, t2) in enumerate(items, 1):
        if rng.random() < 0.5:
            l1, t1, l2, t2 = l2, t2, l1, t1
        pid = f"m{n:02d}"
        s = situations[sid]
        key[pid] = {"id": sid, "kind": kind, "first": l1, "second": l2, "mode": s["mode"]}
        page.append({"pid": pid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "a1": tidy(t1), "a2": tidy(t2)})
    KEY2.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "blind-models.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} pairs -> {WEB / 'blind-models.json'}; key -> {KEY2}")


def score2(args) -> None:
    key = json.loads(KEY2.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    tally = defaultdict(lambda: defaultdict(int))
    for pid, p in picks.items():
        k = key[pid]
        pick = p.get("pick")
        who = {"1": k["first"], "2": k["second"]}.get(pick, {"tie": "равно", "bad": "оба бесполезны"}.get(pick))
        if who:
            group = f"{k['first']} / {k['second']}" if k["kind"] == "ft" else \
                "deepseek / " + (k["second"] if k["first"] == "deepseek" else k["first"])
            tally[" / ".join(sorted(group.split(" / ")))][who] += 1
    lines = ["# Слепая оценка: дешёвая модель против дорогой; 9B без метода против дообученной", ""]
    for g, c in tally.items():
        lines.append(f"- {g}: " + ", ".join(f"{w} {n}" for w, n in sorted(c.items())))
    out = DATA / "blind2_score.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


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
    m2 = sub.add_parser("make2", help="Cheap vs expensive model; 9B plain vs fine-tuned")
    m2.add_argument("--ft", type=int, default=10, help="9B pairs")
    m2.add_argument("--seed", type=int, default=13)
    s2 = sub.add_parser("score2")
    s2.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"make": make, "score": score, "make2": make2, "score2": score2}[args.cmd](args)


if __name__ == "__main__":
    main()
