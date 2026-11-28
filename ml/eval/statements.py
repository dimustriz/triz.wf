#!/usr/bin/env python3
"""Blind human check of problem statements: which method best grasps the real task?

Every ИТОГ starts with «в чём настоящая задача» — the method's statement of
the problem in plain words. People asking rarely understand their own
situation, so restating it well is the first thing a method must do. This
script takes that statement from each answer of the cross experiment and
shows the three methods of one working model side by side, in random order,
on triz.wf/lab/statements.html; the key stays local.

    python eval/statements.py make
    python eval/statements.py score picks.json     # JSON from the page's «Скопировать оценки»
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cross import DATA, MODELS, read  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402
from prompts import METHODS  # noqa: E402

KEY = DATA / "statements_key.json"
KEY1 = DATA / "statements_stage1_key.json"
KEYQ = DATA / "statements_questions_key.json"
# a short label only: «1) **В чём настоящая задача:**», «Настоящая задача.»; not «Задача не в том, чтобы…»
LABEL = re.compile(r"^\W*(1\s*[).]\s*)?\**\s*(в\s+ч[её]м,?\s+(по-\w+,?\s+)?)?(настоящая\s+)?задача"
                   r"[^:.?\n]{0,12}([:.?]\**|\**\s*\n)\s*", re.I)
NEXT = re.compile(r"\n\s*(\**\s*2\s*[).]|\**\s*(предлага|что\s+(предлагаю|можно|делать)|решени))", re.I)


def statement(final: str) -> tuple:
    """(statement, how): the first item of the ИТОГ without its label."""
    lines = [ln for ln in final.splitlines()
             if not re.fullmatch(r"\s*([-*_]\s*){3,}", ln) and not re.fullmatch(r"\W*ИТОГ\W*", ln)]
    text = "\n".join(lines).strip()
    text = re.sub(r"^\W*ИТОГ\W*\s*", "", text)
    m = NEXT.search(text)
    how = "item" if m else "paragraph"
    body = text[: m.start()] if m else text.split("\n\n")[0]
    body = LABEL.sub("", body.strip(), count=1)
    body = re.sub(r"^\W*1\s*[).]\s*", "", body)  # a bare «1)» left without a label
    body = re.sub(r"^\s*#+\s*", "", body, flags=re.M)
    body = re.sub(r"\s+\n", "\n", body).strip()
    return body[:1].upper() + body[1:], how


def make(args) -> None:
    answers = defaultdict(dict)
    for a in read(DATA / "answers.jsonl"):
        answers[(a["id"], a["model_key"])][a["method"]] = a["final"]
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    rng = random.Random(args.seed)

    by_mode = defaultdict(list)
    for sid in sorted(situations):
        by_mode[situations[sid]["mode"]].append(sid)
    chosen = []
    for mode, ids in sorted(by_mode.items()):
        rng.shuffle(ids)
        chosen += ids[: args.per_class]
    rng.shuffle(chosen)
    models = list(MODELS)
    cards, fallback = [], 0
    for n, sid in enumerate(chosen):
        k = next(models[(n + i) % len(models)] for i in range(len(models))
                 if len(answers[(sid, models[(n + i) % len(models)])]) == len(METHODS))
        order = list(METHODS)
        rng.shuffle(order)
        texts = []
        for m in order:
            st, how = statement(answers[(sid, k)][m])
            fallback += how != "item"
            texts.append(st)
        cards.append((sid, k, order, texts))

    tr = translate_all([situations[sid] for sid in chosen], Path("data/eval/translations.json"))
    page, key = [], {}
    for n, (sid, k, order, texts) in enumerate(cards, 1):
        cid = f"s{n:02d}"
        s = situations[sid]
        key[cid] = {"id": sid, "model_key": k, "order": order, "mode": s["mode"]}
        page.append({"cid": cid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "options": texts})
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "statements.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} situations -> {WEB / 'statements.json'}; key -> {KEY}; "
          f"statements taken as first paragraph (no numbered item): {fallback}/{3 * len(page)}")


def tidy_statement(text: str) -> str:
    lines = [ln.rstrip() for ln in text.splitlines()
             if not re.fullmatch(r"\s*([-*_]\s*){3,}", ln) and not re.fullmatch(r"\W*ПОСТАНОВКА\W*", ln)]
    body = re.sub(r"^\W*ПОСТАНОВКА\W*\s*", "", "\n".join(lines).strip())
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"^\s*#+\s*", "", body, flags=re.M)).strip()


def make1(args) -> None:
    """Stage 1: statements written without solutions (cross.py gen --stage statement)."""
    rows = defaultdict(dict)
    for r in read(args.answers):
        rows[(r["id"], r["model_key"])][r["method"]] = r["final"]
    old = json.loads(KEY.read_text(encoding="utf-8"))
    ids = [v["id"] for v in old.values()]  # the same situations as the first statements page
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    models = sorted({k for _, k in rows})
    rng = random.Random(args.seed)
    tr = translate_all([situations[i] for i in ids], Path("data/eval/translations.json"))
    page, key = [], {}
    for n, sid in enumerate(ids):
        k = next(models[(n + i) % len(models)] for i in range(len(models))
                 if len(rows[(sid, models[(n + i) % len(models)])]) == len(METHODS))
        order = list(METHODS)
        rng.shuffle(order)
        cid = f"t{n + 1:02d}"
        s = situations[sid]
        key[cid] = {"id": sid, "model_key": k, "order": order, "mode": s["mode"]}
        page.append({"cid": cid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "options": [tidy_statement(rows[(sid, k)][m]) for m in order]})
    KEY1.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "statements-stage1.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} situations -> {WEB / 'statements-stage1.json'}; key -> {KEY1}")


def make_q(args) -> None:
    """«The system asks»: draft statement + 2–3 questions, three working models side by side."""
    rows = {(r["id"], r["model_key"]): r["final"] for r in read(args.answers) if r["method"] == "Q"}
    stage1 = json.loads(KEY1.read_text(encoding="utf-8"))
    situations = {s["id"]: s for s in read(DATA / "situations.jsonl")}
    models = sorted({k for _, k in rows})
    rng = random.Random(args.seed)
    tr = translate_all([situations[v["id"]] for v in stage1.values()], Path("data/eval/translations.json"))
    page, key = [], {}
    for cid, v in stage1.items():
        sid = v["id"]
        if any((sid, k) not in rows for k in models):
            continue
        order = models[:]
        rng.shuffle(order)
        qid = "q" + cid[1:]
        s = situations[sid]
        key[qid] = {"id": sid, "order": order, "mode": s["mode"]}
        page.append({"cid": qid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                     "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                     "options": [tidy_statement(rows[(sid, k)]) for k in order]})
    KEYQ.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "statements-questions.json").write_text(json.dumps(page, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(page)} situations -> {WEB / 'statements-questions.json'}; key -> {KEYQ}")


def score_q(args) -> None:
    key = json.loads(KEYQ.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    c = defaultdict(lambda: [0, 0])
    none = 0
    for qid, p in picks.items():
        none += bool(p.get("none"))
        for i, k in enumerate(key[qid]["order"]):
            c[k][0] += p.get("best") == i
            c[k][1] += p.get("worst") == i
    line = "; ".join(f"{k}: лучший {b}, худший {w}" for k, (b, w) in sorted(c.items())) + f"; все мимо: {none}"
    (DATA / "statements_questions_score.md").write_text(f"# «Система спрашивает»\n\n{line}\n", encoding="utf-8")
    print(line)


def score(args) -> None:
    key = json.loads((KEY1 if args.stage1 else KEY).read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    best, worst, shown = defaultdict(int), defaultdict(int), defaultdict(int)
    none = 0
    groups = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))  # group -> method -> [best, worst, shown]
    for cid, p in picks.items():
        k = key[cid]
        if p.get("none"):
            none += 1
        if p.get("best") is None and p.get("worst") is None:
            continue
        for i, m in enumerate(k["order"]):
            is_best, is_worst = p.get("best") == i, p.get("worst") == i
            for g in ("все", f"модель {k['model_key']}", f"класс {k['mode']}"):
                c = groups[g][m]
                c[0] += is_best
                c[1] += is_worst
                c[2] += 1
            best[m] += is_best
            worst[m] += is_worst
            shown[m] += 1
    lines = ["# Слепая оценка постановки задачи", "",
             f"Оценено ситуаций: {sum(1 for p in picks.values() if p.get('best') is not None)}; «все мимо»: {none}.", "",
             "Счёт = (лучшая − худшая) / показов; от −1 до +1.", "",
             "| Группа | " + " | ".join(f"{m}: лучш./худш." for m in METHODS) + " | " + " | ".join(f"счёт {m}" for m in METHODS) + " |",
             "|---|" + "---|" * (2 * len(METHODS))]
    for g, by in groups.items():
        lines.append(f"| {g} | " + " | ".join(f"{by[m][0]}/{by[m][1]}" for m in METHODS) + " | "
                     + " | ".join(f"{(by[m][0] - by[m][1]) / by[m][2]:+.2f}" if by[m][2] else "—" for m in METHODS) + " |")
    out = DATA / ("statements_stage1_score.md" if args.stage1 else "statements_score.md")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--per-class", type=int, default=6, help="Situations per task class")
    m.add_argument("--seed", type=int, default=11)
    s = sub.add_parser("score")
    s.add_argument("picks", type=Path)
    s.add_argument("--stage1", action="store_true", help="Score the stage-1 page")
    m1 = sub.add_parser("make1", help="Stage 1: statements without solutions")
    m1.add_argument("--answers", type=Path, default=DATA / "stage1.jsonl")
    m1.add_argument("--seed", type=int, default=17)
    mq = sub.add_parser("make-q", help="Draft statement + questions to the asker, three models")
    mq.add_argument("--answers", type=Path, default=DATA / "stage1.jsonl")
    mq.add_argument("--seed", type=int, default=23)
    sq = sub.add_parser("score-q")
    sq.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"make": make, "score": score, "make1": make1, "make-q": make_q, "score-q": score_q}[args.cmd](args)


if __name__ == "__main__":
    main()
