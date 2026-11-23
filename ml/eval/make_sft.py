#!/usr/bin/env python3
"""Turn teacher analyses (run_methods.py output) into SFT chat datasets, one per method.

The training system prompt is exactly the method prompt used at evaluation, so
«fine-tuned + prompt» vs «base + prompt» isolates what training adds.

Only format checks are applied (has «ИТОГ», not truncated) and they are the
same for both methods — no judge-based filtering, which would leak the judge's
preferences into the data.

    python eval/make_sft.py data/eval/train_answers.jsonl --situations data/eval/train.jsonl -o data/sft
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from run_methods import METHODS, situation_text


def ok(answer: str) -> bool:
    return "ИТОГ" in answer and len(answer) > 800 and not answer.rstrip().endswith((",", ":", "—", "-"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("answers", type=Path)
    parser.add_argument("--situations", type=Path, required=True)
    parser.add_argument("-o", "--outdir", type=Path, required=True)
    parser.add_argument("--val", type=float, default=0.05, help="Validation share")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    situations = {s["id"]: s for s in map(json.loads, args.situations.open(encoding="utf-8"))}
    by_method = defaultdict(dict)
    for r in map(json.loads, args.answers.open(encoding="utf-8")):
        if r["id"] in situations and ok(r["answer"]):
            by_method[r["method"]][r["id"]] = r["answer"]

    # same situations for every method, so the datasets differ only in method
    common = sorted(set.intersection(*(set(v) for v in by_method.values())))
    random.Random(args.seed).shuffle(common)
    n_val = max(1, int(len(common) * args.val))
    split = {"val": common[:n_val], "train": common[n_val:]}

    args.outdir.mkdir(parents=True, exist_ok=True)
    for method, answers in by_method.items():
        for part, ids in split.items():
            path = args.outdir / f"{method}_{part}.jsonl"
            with path.open("w", encoding="utf-8") as out:
                for sid in ids:
                    out.write(json.dumps({"messages": [
                        {"role": "system", "content": METHODS[method]},
                        {"role": "user", "content": situation_text(situations[sid])},
                        {"role": "assistant", "content": answers[sid]},
                    ]}, ensure_ascii=False) + "\n")
            print(f"{method} {part}: {len(ids)} -> {path}")
    dropped = Counter({m: len(situations) - len(v) for m, v in by_method.items()})
    print(f"common situations: {len(common)}; dropped by format check: {dict(dropped)}")


if __name__ == "__main__":
    main()
