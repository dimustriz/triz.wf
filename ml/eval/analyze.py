#!/usr/bin/env python3
"""Statistics for pairwise blind comparisons (run_methods.py judge output).

Per situation and pair (X, Y) the outcome is +1 if X wins in both presentation
orders, −1 if Y wins in both, 0 otherwise (tie or order-dependent). We report
the mean margin with a bootstrap 95% CI and a two-sided sign test on the
non-zero outcomes.

    python eval/analyze.py data/eval/test_neutral.jsonl data/eval/test_author.jsonl -o data/eval/results.md
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from math import comb
from pathlib import Path

TITLES = {
    "understood": "понял проблему", "solves": "решает её", "feasible": "реализуемо",
    "side_effects": "меньше новых проблем", "overall": "**полезнее в целом**",
    "cause": "устраняет причину", "no_compromise": "без компромисса", "simpler": "не усложняет",
}


def sign_test(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def bootstrap(xs: list, n: int = 10000, seed: int = 1) -> tuple:
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(xs) for _ in xs) / len(xs) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n)]


def analyze(path: Path) -> list:
    return analyze_rows([json.loads(line) for line in path.open(encoding="utf-8")])


def analyze_rows(rows: list) -> list:
    crits = [c for c in TITLES if c in rows[0]]
    by = defaultdict(list)
    for r in rows:
        by[(tuple(sorted(r["pair"])), r["id"])].append(r)
    pairs = sorted({k[0] for k in by}, key=lambda p: rows.index(next(r for r in rows if tuple(sorted(r["pair"])) == p)))
    out = []
    for pair in pairs:
        x, y = next(r["pair"] for r in rows if tuple(sorted(r["pair"])) == pair)  # first-seen orientation
        for c in crits:
            scores = []
            for (p, _sid), two in by.items():
                if p != pair or len(two) < 2:
                    continue
                picks = {t[c] for t in two}
                pick = picks.pop() if len(picks) == 1 else None
                scores.append(1 if pick == x else -1 if pick == y else 0)
            w, l = scores.count(1), scores.count(-1)
            lo, hi = bootstrap(scores)
            out.append({"x": x, "y": y, "crit": c, "n": len(scores), "wins": w, "losses": l,
                        "zero": len(scores) - w - l, "margin": sum(scores) / len(scores),
                        "ci": (lo, hi), "p": sign_test(w, l)})
    return out


def table(results: list, title: str) -> list:
    lines = [f"## {title}", "",
             "Перевес = (побед X − побед Y) / ситуаций; победа — только если в обоих порядках показа.", "",
             "| X | Y | Критерий | X | Y | 0 | Перевес X | 95% ДИ | p |", "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        sig = " ✱" if r["p"] < 0.05 else ""
        lines.append(f"| {r['x']} | {r['y']} | {TITLES[r['crit']]} | {r['wins']} | {r['losses']} | {r['zero']} | "
                     f"{r['margin']:+.2f} | [{r['ci'][0]:+.2f}; {r['ci'][1]:+.2f}] | {r['p']:.3f}{sig} |")
    return lines + ["", "✱ — p < 0.05 (знаковый тест; поправка на множественные сравнения не применялась).", ""]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("neutral", type=Path)
    parser.add_argument("author", type=Path, nargs="?")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    lines = ["# Эксперимент: дообучение × метод", "",
             "База Qwen3.5-9B; условия: 0 — без метода; Б/В-prompt — метод в промпте;",
             "Б/В-ft — тот же промпт + LoRA, обученная на 380 разборах учителя по этому методу.",
             "Судья — Claude Sonnet, вслепую, каждая пара в обоих порядках.", ""]
    lines += table(analyze(args.neutral), "Нейтральные критерии (с точки зрения спросившего)")
    if args.author:
        lines += table(analyze(args.author), "Авторские критерии (по замыслу благоприятны методу В)")
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
