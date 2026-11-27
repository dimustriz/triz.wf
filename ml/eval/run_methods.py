#!/usr/bin/env python3
"""Blind comparison of three ways to work a raw situation into a task.

  A — plain model, no method;
  Б — classical TRIZ (contradictions → IFR → separation / principles);
  В — the author's late method (eval/method_v.md).

Every method writes its analysis plus a final «ИТОГ» in plain words without
method jargon. The judge sees only the ИТОГ, in both orders for every pair,
so it cannot tell the method by terminology and position bias cancels out.

    python eval/run_methods.py run   data/eval/situations.jsonl -o data/eval/answers.jsonl
    python eval/run_methods.py judge data/eval/answers.jsonl -o data/eval/verdicts.jsonl
    python eval/run_methods.py report data/eval/answers.jsonl data/eval/verdicts.jsonl -o data/eval/report.md
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from rules import DEFAULT_MODEL, Response, _call, is_fatal, load_env  # noqa: E402,F401

from prompts import FINAL, METHOD_A, METHOD_B, METHOD_V, METHODS, final_part  # noqa: E402,F401


Pick = Literal["1", "2", "tie"]


class NeutralVerdict(Response):
    """Method-neutral: what matters to the person who asked."""

    understood: Pick = Field(description="Кто точнее понял, в чём на самом деле проблема этого человека")
    solves: Pick = Field(description="Чьи предложения действительно решают его проблему, а не соседнюю")
    feasible: Pick = Field(description="Чьи предложения реалистичнее выполнить ему самому, с его ресурсами")
    side_effects: Pick = Field(description="Чьи предложения меньше создают новых проблем, рисков и затрат")
    overall: Pick = Field(description="Какой ответ в целом полезнее этому человеку")
    reason: str = Field(description="Два-три предложения: почему")


class AuthorVerdict(Response):
    """The author's own criteria — reported separately, they favour method В by design."""

    cause: Pick = Field(description="Чьи решения устраняют причину, а не борются с последствиями")
    no_compromise: Pick = Field(description="Чьи решения обходятся без компромисса «немного хуже здесь, немного лучше там»")
    simpler: Pick = Field(description="Чьи решения не усложняют систему (при равном эффекте проще — лучше)")
    reason: str = Field(description="Два-три предложения: почему")


RUBRICS = {
    "neutral": (NeutralVerdict, """Ты опытный практик, который помогает людям с реальными проблемами — техническими,
бытовыми, рабочими и творческими. Человек описал ситуацию, ниже два ответа ему. Сравни их с точки
зрения этого человека. Не учитывай, какой методикой пользовались авторы ответов, и не
отдавай предпочтение какой-либо школе решения задач. Длина, структура и уверенный тон —
не достоинство. Если разницы по критерию нет — tie."""),
    "author": (AuthorVerdict, """Сравни два ответа человеку по трём критериям. Длина и уверенный тон — не
достоинство. Если разницы по критерию нет — tie."""),
}


def complete(model: str, system: str, user: str) -> str:
    return complete_full(model, system, user)[0]


def usage_of(resp) -> dict:
    u = getattr(resp, "usage", None)
    return {"in": getattr(u, "prompt_tokens", 0) or 0, "out": getattr(u, "completion_tokens", 0) or 0}


def complete_full(model: str, system: str, user: str):
    """(text, token usage, model that actually served the request)."""
    import litellm

    litellm.drop_params = True  # e.g. GPT-6 rejects temperature
    extra = {"extra_body": {"thinking": {"type": "disabled"}}} if model.startswith("deepseek/") else {}
    if model.startswith("openrouter/"):
        extra = {"extra_body": {"reasoning": {"enabled": False}}}  # same no-thinking setting for all
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    temp = {"temperature": 0}
    try:
        # 16k: Claude Sonnet 5.5 writes long analyses and at 8k was cut off before the ИТОГ
        resp = litellm.completion(model=model, max_tokens=16000, messages=messages, **temp, **extra)
    except litellm.BadRequestError as exc:
        msg = str(exc).lower()
        if "temperature" in msg:  # newer models (Claude Sonnet 5.5) refuse it; use their default
            resp = litellm.completion(model=model, max_tokens=16000, messages=messages, **extra)
        elif "reasoning is mandatory" in msg:
            # some models (gpt-oss, GPT-6, Gemini 4) cannot turn reasoning off; keep it minimal
            resp = litellm.completion(model=model, max_tokens=16000, messages=messages, **temp,
                                      extra_body={"reasoning": {"effort": "low"}})
        else:
            raise
    return resp.choices[0].message.content or "", usage_of(resp), getattr(resp, "model", None)


def situation_text(s: dict) -> str:
    return f"{s['title']}\n\n{s['text']}"


def run(args) -> None:
    situations = [json.loads(line) for line in args.input.open(encoding="utf-8")]
    done = set()
    if args.output.exists():
        done = {(r["id"], r["method"]) for r in map(json.loads, args.output.open(encoding="utf-8"))}
    methods = args.methods or list(METHODS)
    label = lambda m: f"{m}:{args.label}" if args.label else m  # noqa: E731
    jobs = [(s, m) for s in situations for m in methods if (s["id"], label(m)) not in done]

    stop = []

    def work(job):
        s, m = job
        if stop:
            return None
        try:
            text = complete(args.model, METHODS[m], situation_text(s))
        except Exception as exc:  # noqa: BLE001 - skip, a rerun retries it
            print(f"fail {s['id']} {label(m)}: {str(exc)[:200]}", file=sys.stderr)
            if is_fatal(exc) and not stop:
                stop.append(exc)
                print("stopping: provider account problem (balance/auth); rerun to resume", file=sys.stderr)
            return None
        return {"id": s["id"], "method": label(m), "model": args.model, "answer": text, "final": final_part(text)}

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("a", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as pool:
        for row in pool.map(work, jobs):
            if row is None:
                continue
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(f"{row['id']} {row['method']}: {len(row['answer'])} chars, final {len(row['final'])}")


def judge(args) -> None:
    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    answers = defaultdict(dict)
    for r in map(json.loads, args.input.open(encoding="utf-8")):
        answers[r["id"]][r["method"]] = r["final"]
    situations = {s["id"]: s for s in map(json.loads, args.situations.open(encoding="utf-8"))}
    explicit = [tuple(p.split(",")) for p in args.pairs or []]

    def pairs(keys):
        if explicit:
            return [p for p in explicit if p[0] in keys and p[1] in keys]
        if args.anchor:  # only compare every other entry with the anchor
            return [(args.anchor, k) for k in keys if k != args.anchor and args.anchor in keys]
        return list(itertools.combinations(keys, 2))

    schema, system = RUBRICS[args.rubric]
    crits = [f for f in schema.model_fields if f != "reason"]

    jobs = [
        (sid, first, second)
        for sid, by in answers.items()
        for x, y in pairs(sorted(by))
        for first, second in ((x, y), (y, x))
    ]

    def work(job):
        sid, m1, m2 = job
        user = (f"Ситуация:\n{situation_text(situations[sid])}\n\n"
                f"=== Ответ 1 ===\n{answers[sid][m1]}\n\n=== Ответ 2 ===\n{answers[sid][m2]}")
        try:
            v, completion = _call(client, args.model, schema, system, user, raw=True)
        except Exception as exc:  # noqa: BLE001
            print(f"fail {sid} {m1}/{m2}: {str(exc)[:200]}", file=sys.stderr)
            return None
        pick = {"1": m1, "2": m2, "tie": "tie"}
        return {"id": sid, "pair": [m1, m2], "judge": args.model, "rubric": args.rubric,
                "served_model": getattr(completion, "model", None),
                "response_id": getattr(completion, "id", None),
                **{k: pick[getattr(v, k)] for k in crits}, "reason": v.reason}

    with args.output.open("w", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as pool:
        for row in pool.map(work, jobs):
            if row is not None:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(jobs)} comparisons -> {args.output}")


def report(args) -> None:
    verdicts = [json.loads(line) for line in args.verdicts.open(encoding="utf-8")]
    situations = {s["id"]: s for s in map(json.loads, args.situations.open(encoding="utf-8"))}
    answers = defaultdict(dict)
    for r in map(json.loads, args.answers.open(encoding="utf-8")):
        answers[r["id"]][r["method"]] = r["answer"]

    lines = ["# Слепое сравнение способов", "",
             "A — без метода; Б — классическая ТРИЗ; В — поздний метод автора.",
             "Судья видел только «ИТОГ» без терминов, каждую пару — в обоих порядках.", ""]
    titles = {"understood": "Понял проблему", "solves": "Решает её", "feasible": "Реализуемо",
              "side_effects": "Меньше новых проблем", "overall": "Полезнее в целом",
              "cause": "Устраняет причину (авторский)", "no_compromise": "Без компромисса (авторский)",
              "simpler": "Не усложняет (авторский)", "task": "Увидел задачу (старая шкала)",
              "solutions": "Решения (старая шкала)"}
    present = [c for c in titles if any(c in v for v in verdicts)]
    for crit, title in ((c, titles[c]) for c in present):
        wins, games = Counter(), Counter()
        for v in verdicts:
            for m in v["pair"]:
                games[m] += 1
            if v[crit] != "tie":
                wins[v[crit]] += 1
        lines += [f"## {title}", "", "| Способ | Побед | Сравнений | Доля |", "|---|---|---|---|"]
        lines += [f"| {m} | {wins[m]} | {games[m]} | {wins[m] / games[m]:.0%} |" for m in sorted(games)]
        consistent = Counter()
        by_pair = defaultdict(list)
        for v in verdicts:
            by_pair[(v["judge"], v["id"], tuple(sorted(v["pair"])))].append(v[crit])
        for picks in by_pair.values():
            consistent["согласован" if len(set(picks)) == 1 else "зависит от порядка"] += 1
        lines += ["", f"Устойчивость к порядку: {dict(consistent)}", ""]

    lines += ["## Ответы по ситуациям", ""]
    for sid, by in answers.items():
        s = situations[sid]
        lines += [f"### {s['title']}", "", f"[источник]({s['link']}) · {s['author']} · CC BY-SA", ""]
        for m in sorted(by):
            lines += [f"<details><summary>Способ {m}</summary>", "", by[m], "", "</details>", ""]
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print(f"report -> {args.output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("input", type=Path)
    r.add_argument("-o", "--output", type=Path, required=True)
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--methods", nargs="+", choices=list(METHODS), help="Subset of methods (default: all)")
    r.add_argument("--label", help="Suffix for the method key, e.g. a model name (В:qwen-9b)")
    r.add_argument("--workers", type=int, default=8)
    r.set_defaults(func=run)
    j = sub.add_parser("judge")
    j.add_argument("input", type=Path)
    j.add_argument("-o", "--output", type=Path, required=True)
    j.add_argument("--situations", type=Path, default=Path("data/eval/situations.jsonl"))
    j.add_argument("--model", default=DEFAULT_MODEL)
    j.add_argument("--anchor", help="Compare every entry only with this one (e.g. «В»)")
    j.add_argument("--pairs", nargs="+", help="Explicit pairs to compare, e.g. «Б:ft,Б:prompt»")
    j.add_argument("--rubric", choices=list(RUBRICS), default="neutral")
    j.add_argument("--workers", type=int, default=8)
    j.set_defaults(func=judge)
    p = sub.add_parser("report")
    p.add_argument("answers", type=Path)
    p.add_argument("verdicts", type=Path)
    p.add_argument("--situations", type=Path, default=Path("data/eval/situations.jsonl"))
    p.add_argument("-o", "--output", type=Path, required=True)
    p.set_defaults(func=report)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
