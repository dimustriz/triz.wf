#!/usr/bin/env python3
"""Cross experiment: does a method help across model families, by task class?

Five working models from different families each answer every situation by
three methods (A — no method, Б — classical TRIZ, В — the author's method).
Judges from three families compare the methods pairwise within one working
model, blind, in both orders; a judge never sees answers of its own family,
so no family grades itself. Every call records token usage for the cost.

    python eval/cross.py prepare                     # data/eval/cross/{situations,pilot}.jsonl
    python eval/cross.py gen   data/eval/cross/pilot.jsonl -o data/eval/cross/pilot_answers.jsonl
    python eval/cross.py judge data/eval/cross/pilot_answers.jsonl -o data/eval/cross/pilot_verdicts.jsonl
    python eval/cross.py report data/eval/cross/pilot_answers.jsonl data/eval/cross/pilot_verdicts.jsonl \\
        -o data/eval/cross/pilot_report.md
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import analyze_rows  # noqa: E402
from prompts import METHODS, STATEMENT_METHODS, final_part, statement_part  # noqa: E402
from run_methods import RUBRICS, _call, complete_full, is_fatal, situation_text, usage_of  # noqa: E402

# key: (litellm model id, family)
MODELS = {
    "qwen": ("openrouter/qwen/qwen3.8-27b", "qwen"),
    "deepseek": ("deepseek/deepseek-v4-pro", "deepseek"),
    "claude": ("anthropic/claude-sonnet-5-5", "anthropic"),
    "gpt": ("openrouter/openai/gpt-6.2-sol", "openai"),
    "gemini": ("openrouter/google/gemini-4-carbon", "google"),
}
JUDGES = {"claude": MODELS["claude"], "gpt": MODELS["gpt"], "gemini": MODELS["gemini"]}
# $ per 1M tokens (in, out), OpenRouter list prices on 2026-11-27; DeepSeek direct is close
PRICES = {"qwen": (0.06, 1.96), "deepseek": (0.89, 1.51), "claude": (2, 10), "gpt": (2, 10), "gemini": (2, 10)}

DATA = Path("data/eval/cross")


def read(path: Path) -> list:
    return [json.loads(line) for line in path.open(encoding="utf-8")] if path.exists() else []


def has_final(text: str) -> bool:
    return final_part(text) != (text or "").strip()


def judges_for(model_key: str) -> list:
    family = MODELS[model_key][1]
    return [j for j, (_, f) in JUDGES.items() if f != family]


def provider(model_id: str) -> str:
    return model_id.split("/")[0]


def prepare(args) -> None:
    rows = read(Path("data/eval/test.jsonl")) + read(Path("data/eval/test_creative_final.jsonl"))
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "situations.jsonl").open("w", encoding="utf-8") as out:
        for s in rows:
            out.write(json.dumps(s, ensure_ascii=False) + "\n")
    rng = random.Random(args.seed)
    by_mode = defaultdict(list)
    for s in rows:
        by_mode[s["mode"]].append(s)
    pilot = [rng.choice(sorted(g, key=lambda s: s["id"])) for _, g in sorted(by_mode.items())]
    with (DATA / "pilot.jsonl").open("w", encoding="utf-8") as out:
        for s in pilot:
            out.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"{len(rows)} situations ({', '.join(f'{m} {len(g)}' for m, g in sorted(by_mode.items()))}); "
          f"pilot: {', '.join(s['id'] for s in pilot)}")


def run_jobs(jobs, work, output: Path, workers: int) -> None:
    """Run jobs in parallel, append rows as they come, stop a provider on balance/auth errors."""
    stopped = set()

    def guarded(job):
        prov = job[-1]
        if prov in stopped:
            return None
        try:
            return work(job)
        except Exception as exc:  # noqa: BLE001 - skip; a rerun retries it
            name = " ".join(j["id"] if isinstance(j, dict) else str(j) for j in job[:-1])
            print(f"fail {name}: {str(exc)[:200]}", file=sys.stderr)
            if is_fatal(exc) and prov not in stopped:
                stopped.add(prov)
                print(f"stopping {prov}: account problem (balance/auth); rerun to resume", file=sys.stderr)
            return None

    output.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with output.open("a", encoding="utf-8") as out, ThreadPoolExecutor(workers) as pool:
        for row in pool.map(guarded, jobs):
            if row is not None:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                n += 1
    print(f"{n}/{len(jobs)} done -> {output}" + (f"; stopped: {', '.join(sorted(stopped))}" if stopped else ""))


def gen(args) -> None:
    situations = read(args.input)
    done = {(r["id"], r["model_key"], r["method"]) for r in read(args.output)}
    keys = args.models or list(MODELS)
    methods = args.methods or list(METHODS)
    jobs = [(s, k, m, provider(MODELS[k][0])) for s in situations for k in keys for m in methods
            if (s["id"], k, m) not in done]

    # --stage statement: stage 1 of the two-stage protocol, the problem statement only
    prompts, part = (STATEMENT_METHODS, statement_part) if args.stage == "statement" else (METHODS, final_part)

    def model_id(k):  # --via-openrouter: the same model when the direct account is empty (DeepSeek, Qwen)
        mid = MODELS[k][0]
        return mid if not args.via_openrouter or mid.startswith("openrouter/") else "openrouter/" + mid

    def work(job):
        s, k, m, _ = job
        text, usage, served = complete_full(model_id(k), prompts[m], situation_text(s))
        final = part(text)
        found = final != (text or "").strip() or re.match(r"\W*(ИТОГ|ПОСТАНОВКА)", final)
        if not found:  # the reader sees only the final block; without it nothing is blind
            raise ValueError(f"no final block ({usage['out']} tokens out)")
        return {"id": s["id"], "model_key": k, "method": m, "model": model_id(k), "served_model": served,
                "stage": args.stage, "answer": text, "final": final, "usage": usage}

    run_jobs(jobs, work, args.output, args.workers)


def judge(args) -> None:
    import instructor
    import litellm

    litellm.drop_params = True
    # JSON in the reply text, the same for all judges: Claude Sonnet 5.5 refuses forced tool calls
    client = instructor.from_litellm(litellm.completion, mode=instructor.Mode.MD_JSON)
    finals = defaultdict(dict)
    for r in read(args.input):
        finals[(r["id"], r["model_key"])][r["method"]] = r["final"]
    situations = {s["id"]: s for s in read(args.situations)}
    done = {(r["id"], r["model_key"], r["judge_key"], *r["pair"]) for r in read(args.output)}
    schema, system = RUBRICS["neutral"]
    crits = [f for f in schema.model_fields if f != "reason"]
    wanted = args.judges or list(JUDGES)
    # --self: a model judges its own answers (the self-preference check), not part of the main design
    judges_of = (lambda k: [k] if k in args.self else []) if args.self else (lambda k: [j for j in judges_for(k) if j in wanted])

    jobs = [
        (sid, k, j, first, second, provider(MODELS[j][0]))
        for (sid, k), by in finals.items()
        for j in judges_of(k)
        for x, y in itertools.combinations(sorted(by), 2)
        for first, second in ((x, y), (y, x))
        if (sid, k, j, first, second) not in done
    ]

    def work(job):
        sid, k, j, m1, m2, _ = job
        user = (f"Ситуация:\n{situation_text(situations[sid])}\n\n"
                f"=== Ответ 1 ===\n{finals[(sid, k)][m1]}\n\n=== Ответ 2 ===\n{finals[(sid, k)][m2]}")
        v, completion = _call(client, MODELS[j][0], schema, system, user, raw=True)
        pick = {"1": m1, "2": m2, "tie": "tie"}
        return {"id": sid, "model_key": k, "judge_key": j, "pair": [m1, m2],
                "served_model": getattr(completion, "model", None), "usage": usage_of(completion),
                **{c: pick[getattr(v, c)] for c in crits}, "reason": v.reason}

    run_jobs(jobs, work, args.output, args.workers)


def outcome(two: list, crit: str, x: str, y: str) -> int:
    picks = {t[crit] for t in two}
    pick = picks.pop() if len(picks) == 1 else None
    return 1 if pick == x else -1 if pick == y else 0


def cost(rows: list, key: str) -> float:
    return sum((r["usage"]["in"] * PRICES[r[key]][0] + r["usage"]["out"] * PRICES[r[key]][1]) / 1e6 for r in rows)


def report(args) -> None:
    answers, verdicts = read(args.answers), read(args.verdicts)
    situations = {s["id"]: s for s in read(args.situations)}
    pairs = [("A", "Б"), ("A", "В"), ("Б", "В")]
    lines = ["# Перекрёстный эксперимент: помогает ли метод разным моделям", "",
             f"Ситуаций: {len({a['id'] for a in answers})}; рабочие модели: "
             + ", ".join(f"{k} ({MODELS[k][0].split('/')[-1]})" for k in MODELS) + ".",
             "Судьи: " + ", ".join(JUDGES) + "; судья не оценивает ответы своего семейства.",
             "Победа засчитывается, только если судья выбрал один ответ в обоих порядках показа.", ""]

    lines += ["## Перевес «в целом» по моделям и судьям", "",
              "| Модель | Судья | Пара X–Y | X | Y | 0 | Перевес X | 95% ДИ | p |", "|---|---|---|---|---|---|---|---|---|"]
    for k in MODELS:
        for j in sorted({v["judge_key"] for v in verdicts if v["model_key"] == k}, key=lambda j: (j == k, j)):
            rows = [v for v in verdicts if v["model_key"] == k and v["judge_key"] == j]
            if not rows:
                continue
            for r in analyze_rows(rows):
                if r["crit"] != "overall":
                    continue
                lines.append(f"| {k} | {j + (' (сам)' if j == k else '')} | {r['x']}–{r['y']} | {r['wins']} | {r['losses']} | {r['zero']} | "
                             f"{r['margin']:+.2f} | [{r['ci'][0]:+.2f}; {r['ci'][1]:+.2f}] | {r['p']:.3f} |")

    # per class, pooled over models and judges (units are not independent: descriptive only)
    by = defaultdict(list)
    for v in verdicts:
        by[(v["id"], v["model_key"], v["judge_key"], tuple(sorted(v["pair"])))].append(v)
    lines += ["", "## По классам задач (все модели и судьи вместе, описательно)", "",
              "| Класс | " + " | ".join(f"{x}–{y}" for x, y in pairs) + " |", "|---|" + "---|" * len(pairs)]
    modes = sorted({s["mode"] for s in situations.values()})
    for mode in modes:
        cells = []
        for x, y in pairs:
            sc = [outcome(two, "overall", x, y) for (sid, _, _, p), two in by.items()
                  if p == tuple(sorted((x, y))) and len(two) == 2 and situations[sid]["mode"] == mode]
            cells.append(f"{mean(sc):+.2f} (n={len(sc)})" if sc else "—")
        lines.append(f"| {mode} | " + " | ".join(cells) + " |")

    # judge agreement on the same answers
    per = defaultdict(dict)
    for (sid, k, j, p), two in by.items():
        if len(two) == 2:
            per[(sid, k, p)][j] = outcome(two, "overall", *p)
    agree = [len(set(js.values())) == 1 for js in per.values() if len(js) >= 2]
    consistent = [len({t["overall"] for t in two}) == 1 for two in by.values() if len(two) == 2]
    lines += ["", "## Надёжность судей", "",
              f"- Судьи согласны в исходе (на одних и тех же ответах): "
              f"{sum(agree)}/{len(agree)}" + (f" = {sum(agree) / len(agree):.0%}" if agree else ""),
              f"- Судья выбрал одно и то же в обоих порядках показа: "
              f"{sum(consistent)}/{len(consistent)}" + (f" = {sum(consistent) / len(consistent):.0%}" if consistent else "")]

    # length: judges may prefer the longer answer, and a method makes answers longer
    length = {(a["id"], a["model_key"], a["method"]): len(a["final"]) for a in answers}
    longer = defaultdict(lambda: [0, 0])
    for (sid, k, j, p), two in by.items():
        w = outcome(two, "overall", *p) if len(two) == 2 else 0
        if not w:
            continue
        win, lose = (p[0], p[1]) if w == 1 else (p[1], p[0])
        lw, ll = length[(sid, k, win)], length[(sid, k, lose)]
        if abs(lw - ll) >= 0.1 * max(lw, ll):
            for key in (f"модель {k}", f"судья {j}"):
                longer[key][0] += lw > ll
                longer[key][1] += 1
    lines += ["", "## Влияние длины", "", "Доля побед более длинного ИТОГа (разница длин > 10%):", ""]
    lines += [f"- {key}: {a}/{n} = {a / n:.0%}" for key, (a, n) in longer.items()]
    lines += ["", "Перевес метода над A только на парах, где ИТОГи почти одной длины "
              "(+ — метод лучше; все судьи вместе, описательно):", "",
              "| Модель | Б, разница < 15% | В, разница < 15% | Б, разница < 30% | В, разница < 30% |", "|---|---|---|---|---|"]
    for k in MODELS:
        cells = []
        for tol in (0.15, 0.30):
            for m in ("Б", "В"):
                sc = []
                for (sid, kk, _, p), two in by.items():
                    if kk != k or p != tuple(sorted(("A", m))) or len(two) != 2:
                        continue
                    la, lm = length[(sid, k, "A")], length[(sid, k, m)]
                    if abs(la - lm) < tol * max(la, lm):
                        sc.append(outcome(two, "overall", m, "A"))
                cells.append(f"{mean(sc):+.2f} ({sc.count(1)}:{sc.count(-1)}, n={len(sc)})" if sc else "—")
        lines.append(f"| {k} | " + " | ".join([cells[0], cells[1], cells[2], cells[3]]) + " |")

    lines += ["", "## Длина ИТОГа (символов, среднее)", "", "| Модель | " + " | ".join(METHODS) + " |",
              "|---|" + "---|" * len(METHODS)]
    for k in MODELS:
        cells = [f"{mean(len(a['final']) for a in answers if a['model_key'] == k and a['method'] == m):.0f}"
                 if any(a['model_key'] == k and a['method'] == m for a in answers) else "—" for m in METHODS]
        lines.append(f"| {k} | " + " | ".join(cells) + " |")

    gen_cost = cost(answers, "model_key")
    judge_cost = cost(verdicts, "judge_key")
    n = len({a["id"] for a in answers}) or 1
    lines += ["", "## Стоимость (по прайсу, примерно)", "",
              "| Этап | " + " | ".join(MODELS) + " | Всего |", "|---|" + "---|" * (len(MODELS) + 1),
              "| ответы | " + " | ".join(f"${cost([a for a in answers if a['model_key'] == k], 'model_key'):.2f}" for k in MODELS)
              + f" | ${gen_cost:.2f} |",
              "| судьи | " + " | ".join(f"${cost([v for v in verdicts if v['judge_key'] == k], 'judge_key'):.2f}"
                                    if any(v["judge_key"] == k for v in verdicts) else "—" for k in MODELS) + f" | ${judge_cost:.2f} |",
              "", f"На ситуацию: ${(gen_cost + judge_cost) / n:.2f}; на все {len(situations)} — "
              f"≈ ${(gen_cost + judge_cost) / n * len(situations):.0f}.", ""]
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--seed", type=int, default=1)
    g = sub.add_parser("gen")
    g.add_argument("input", type=Path)
    g.add_argument("-o", "--output", type=Path, required=True)
    g.add_argument("--models", nargs="+", choices=list(MODELS))
    g.add_argument("--workers", type=int, default=5)
    g.add_argument("--methods", nargs="+", help="Subset of methods, e.g. A2 (statement format v2)")
    g.add_argument("--via-openrouter", action="store_true", help="Call direct-provider models through OpenRouter")
    g.add_argument("--stage", choices=["answer", "statement"], default="answer",
                   help="statement: the problem statement only, no solutions (stage 1)")
    j = sub.add_parser("judge")
    j.add_argument("input", type=Path)
    j.add_argument("-o", "--output", type=Path, required=True)
    j.add_argument("--situations", type=Path, default=DATA / "situations.jsonl")
    j.add_argument("--judges", nargs="+", choices=list(JUDGES))
    j.add_argument("--self", nargs="+", choices=list(MODELS), default=[],
                   help="Instead: these models judge their own answers (self-preference check)")
    j.add_argument("--workers", type=int, default=5)
    r = sub.add_parser("report")
    r.add_argument("answers", type=Path)
    r.add_argument("verdicts", type=Path)
    r.add_argument("--situations", type=Path, default=DATA / "situations.jsonl")
    r.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    {"prepare": prepare, "gen": gen, "judge": judge, "report": report}[args.cmd](args)


if __name__ == "__main__":
    main()
