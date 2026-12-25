#!/usr/bin/env python3
"""Absolute check of free answers: does a strong model, with no method, get it right?

Pairwise review cannot see when both answers miss the point; «equivalent» is
not «correct». Here every situation gets one answer by a strong model without
any method (method A of the cross experiment, Claude or GPT in turn), and the
expert rates it alone: is the real task understood, does the solution work,
what is missing. Shown at /lab/absolute.

    python eval/absolute.py make
    python eval/absolute.py score picks.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cross import DATA, read  # noqa: E402
from make_blind import KEY as BLIND_KEY, KEY2 as BLIND_KEY2, tidy  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402

KEY = DATA / "absolute_key.json"
MODELS = ("claude", "gpt")


def make(args) -> None:
    answers = {(a["id"], a["model_key"]): a["final"] for a in read(DATA / "answers.jsonl") if a["method"] == "A"}
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    seen = set()
    for path in (BLIND_KEY, BLIND_KEY2):
        if path.exists():
            seen |= {v["id"] for v in json.loads(path.read_text(encoding="utf-8")).values()}
    rng = random.Random(args.seed)
    by_mode = defaultdict(list)
    for sid in sorted(situations):
        if all((sid, k) in answers for k in MODELS):
            by_mode[situations[sid]["mode"]].append(sid)
    chosen = []
    for mode, ids in sorted(by_mode.items()):
        rng.shuffle(ids)
        ids.sort(key=lambda sid: sid in seen)  # unseen first
        chosen += ids[: args.per_class]
    rng.shuffle(chosen)

    tr = translate_all([situations[sid] for sid in chosen], Path("data/eval/translations.json"))
    page, key = [], {}
    for n, sid in enumerate(chosen, 1):
        k = MODELS[n % len(MODELS)]
        cid = f"a{n:02d}"
        s = situations[sid]
        key[cid] = {"id": sid, "model_key": k, "mode": s["mode"], "seen_before": sid in seen}
        page.append({"cid": cid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "answer": tidy(answers[(sid, k)])})
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "absolute.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} answers -> {WEB / 'absolute.json'}; seen before: {sum(v['seen_before'] for v in key.values())}")


def score(args) -> None:
    key = json.loads(KEY.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    groups = defaultdict(lambda: {"task": Counter(), "solution": Counter()})
    for cid, p in picks.items():
        k = key[cid]
        for g in ("все", f"модель {k['model_key']}", f"класс {k['mode']}"):
            for q in ("task", "solution"):
                if p.get(q):
                    groups[g][q][p[q]] += 1
    names = {"yes": "да", "partly": "отчасти", "no": "нет"}
    lines = ["# Абсолютная оценка свободных ответов (без метода)", "",
             "| Группа | Задача понята: да / отчасти / нет | Решение годится: да / отчасти / нет |", "|---|---|---|"]
    for g, c in groups.items():
        cell = lambda q: " / ".join(str(c[q][x]) for x in names)  # noqa: E731
        lines.append(f"| {g} | {cell('task')} | {cell('solution')} |")
    (DATA / "absolute_score.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--per-class", type=int, default=6)
    m.add_argument("--seed", type=int, default=41)
    s = sub.add_parser("score")
    s.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"make": make, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
