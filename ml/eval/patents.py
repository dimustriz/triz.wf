#!/usr/bin/env python3
"""Decisive check: does searching patents by contradiction beat searching by meaning?

A person who does not know the solution does not know its words either; a
plain search finds patents from his own field in his own words. The TRIZ
premise is that the same contradiction has already been resolved elsewhere,
often in another industry. So both situations and patents are reduced to a
domain-free contradiction («X must be high to get A and low to get B»), and
search B matches those; search A matches the situation text with the patent
abstract (what an ordinary semantic search does). Top-5 of each, pooled and
shuffled, are reviewed blind at /lab/patents: does the patent suggest a
solution? Stop rule, fixed in advance: B must give at least 1.5× the helpful
patents of A and help in more situations; otherwise the patent direction closes.

Data: BIG-PATENT (US patents, CC BY 4.0), abstracts of two test shards.

    python eval/patents.py label-situations
    python eval/patents.py label-patents --limit 200      # cost probe first
    python eval/patents.py label-patents
    python eval/patents.py search
    python eval/patents.py page
    python eval/patents.py score picks.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from rules import Response, _call, is_fatal  # noqa: E402  (also loads .env)
from cross import DATA as CROSS, read  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402

DATA = Path("data/patents")
LABELER = "openrouter/deepseek/deepseek-v4.1-flash"
SITUATION_MODEL = "openrouter/openai/gpt-6.2-sol"
KEY = DATA / "key.json"
TOP = 5


class Conflict(Response):
    resolves: bool = Field(description=(
        "Patent: true if the invention overcomes a trade-off — improves one thing without the usual "
        "loss in another (or makes two opposite requirements compatible). Situation: always true."))
    conflict: str = Field(description=(
        "The trade-off in domain-free words, no product or industry nouns: «a [generic element, e.g. "
        "layer, gap, flow, joint, signal, opening] must be [property] to [benefit A], and [opposite "
        "property] to [benefit B]». Empty if resolves is false."))
    principle: str = Field(description="Patent: how it is overcome, domain-free, one sentence. Situation: empty.")
    field: str = Field(description="Technical field in 1–3 words")


PATENT_PROMPT = """You read a patent abstract. Decide whether the invention overcomes a trade-off,
and if so describe the trade-off and its resolution in abstract, domain-free terms, so that the
same trade-off in a completely different industry would be described with the same words."""

SITUATION_PROMPT = """A person describes a practical problem. Find the core trade-off behind it (what
has to be one way for one reason and the opposite way for another) and describe it in abstract,
domain-free terms, so that the same trade-off in a completely different industry would be described
with the same words. resolves is always true here; principle is empty."""


def client():
    import instructor
    import litellm

    litellm.drop_params = True
    litellm.request_timeout = 60  # a dropped connection must not hold a worker for minutes
    return instructor.from_litellm(litellm.completion, mode=instructor.Mode.MD_JSON)


def label_situations(args) -> None:
    rows = [s for s in read(CROSS / "situations.jsonl") if s["mode"] in ("engineering", "everyday")]
    c = client()

    def work(s):
        v = _call(c, SITUATION_MODEL, Conflict, SITUATION_PROMPT, f"{s['title']}\n\n{s['text']}")
        return {"id": s["id"], "conflict": v.conflict, "field": v.field}

    with ThreadPoolExecutor(4) as tp:
        out = list(tp.map(work, rows))
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "situations.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    print(f"{len(out)} situations -> {DATA / 'situations.jsonl'}")


def abstracts() -> list:
    import pyarrow.parquet as pq

    out = []
    for f in sorted(DATA.glob("test-*.parquet")):
        for i, row in enumerate(pq.read_table(f, columns=["abstract"]).to_pylist()):
            out.append({"pid": f"{f.stem}-{i:05d}", "abstract": row["abstract"].strip()})
    return out


def label_patents(args) -> None:
    out_path = DATA / "labels.jsonl"
    done = {r["pid"] for r in read(out_path)}
    todo = [p for p in abstracts() if p["pid"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    c, stop = client(), []

    def work(p):
        if stop:
            return None
        try:
            v, completion = _call(c, LABELER, Conflict, PATENT_PROMPT, p["abstract"], raw=True)
        except Exception as exc:  # noqa: BLE001 - skip; a rerun retries it
            if is_fatal(exc) and not stop:
                stop.append(exc)
                print("stopping: balance/auth problem; rerun to resume", file=sys.stderr)
            return None
        u = getattr(completion, "usage", None)
        return {"pid": p["pid"], "resolves": v.resolves, "conflict": v.conflict, "principle": v.principle,
                "field": v.field, "usage": {"in": getattr(u, "prompt_tokens", 0), "out": getattr(u, "completion_tokens", 0)}}

    n = 0
    with out_path.open("a", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as tp:
        for row in tp.map(work, todo):
            if row:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                n += 1
    rows = read(out_path)
    tin, tout = sum(r["usage"]["in"] for r in rows), sum(r["usage"]["out"] for r in rows)
    cost = (tin * 0.14 + tout * 0.42) / 1e6
    print(f"{n} labelled now, {len(rows)} total, resolves {sum(r['resolves'] for r in rows)}; "
          f"≈${cost:.2f} so far, ≈${cost / len(rows) * 26830:.2f} for all 26 830")


EMBED_MODEL = "BAAI/bge-small-en-v1.5"  # all texts here are English; small and fast on CPU


def embed(texts: list, chunk: int = 2000):
    """Normalised embeddings, cached per chunk so an interrupted run resumes."""
    import hashlib

    import numpy as np
    from fastembed import TextEmbedding

    cache = DATA / "emb"
    cache.mkdir(parents=True, exist_ok=True)
    model, parts = None, []
    for start in range(0, len(texts), chunk):
        part = texts[start : start + chunk]
        key = hashlib.sha256((EMBED_MODEL + "\x00" + "\x00".join(part)).encode()).hexdigest()[:16]
        path = cache / f"{key}.npy"
        if not path.exists():
            model = model or TextEmbedding(EMBED_MODEL, cache_dir="data/cache")
            vecs = np.array(list(model.embed(part, batch_size=64)), dtype=np.float32)
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
            np.save(path, vecs)
            print(f"embedded {start + len(part)}/{len(texts)}", flush=True)
        parts.append(np.load(path))
    return np.vstack(parts)


def search(args) -> None:
    import numpy as np

    pats = {p["pid"]: p["abstract"] for p in abstracts()}
    labels = [r for r in read(DATA / "labels.jsonl") if r["resolves"] and r["conflict"].strip()]
    sits = read(DATA / "situations.jsonl")
    full = {s["id"]: s for s in read(CROSS / "situations.jsonl")}
    pids = sorted(pats)
    a_vecs = embed([pats[p] for p in pids])
    a_sit = embed([f"{full[s['id']]['title']}\n\n{full[s['id']]['text']}" for s in sits])
    b_vecs = embed([r["conflict"] for r in labels])
    b_sit = embed([s["conflict"] for s in sits])
    results = []
    for i, s in enumerate(sits):
        a = [pids[j] for j in np.argsort(-(a_vecs @ a_sit[i]))[:TOP]]
        b = [labels[j]["pid"] for j in np.argsort(-(b_vecs @ b_sit[i]))[:TOP]]
        results.append({"id": s["id"], "A": a, "B": b})
    (DATA / "search.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")
    overlap = sum(len(set(r["A"]) & set(r["B"])) for r in results)
    print(f"{len(results)} situations; patents with a trade-off: {len(labels)}; overlap A∩B: {overlap}")


def page(args) -> None:
    pats = {p["pid"]: p["abstract"] for p in abstracts()}
    full = {s["id"]: s for s in read(CROSS / "situations.jsonl")}
    rng = random.Random(args.seed)
    results = read(DATA / "search.jsonl")
    tr_s = translate_all([full[r["id"]] for r in results], Path("data/eval/translations.json"))
    need = {pid for r in results for pid in r["A"] + r["B"]}
    tr_p = translate_all([{"id": pid, "title": "Реферат патента", "text": pats[pid]} for pid in sorted(need)],
                         DATA / "translations.json")
    out, key = [], {}
    for n, r in enumerate(results, 1):
        s = full[r["id"]]
        pool = list(dict.fromkeys(r["A"] + r["B"]))
        rng.shuffle(pool)
        cid = f"x{n:02d}"
        key[cid] = {"id": r["id"], "items": [{"pid": p, "A": p in r["A"], "B": p in r["B"]} for p in pool]}
        out.append({"cid": cid, "title_ru": tr_s[s["id"]]["title"], "text_ru": tr_s[s["id"]]["text"],
                    "title": s["title"], "text": s["text"], "link": s["link"], "author": s.get("author"),
                    "license": s.get("license"),
                    "patents": [{"ru": tr_p[p]["text"], "en": pats[p]} for p in pool]})
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "patents.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(out)} situations, {sum(len(o['patents']) for o in out)} patents -> {WEB / 'patents.json'}")


def score(args) -> None:
    key = json.loads(KEY.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    hits = defaultdict(float)  # yes = 1, partly = 0.5
    sits = defaultdict(int)
    seen = 0
    for cid, marks in picks.items():
        got = defaultdict(float)
        for i, mark in (marks.get("marks") or {}).items():
            item = key[cid]["items"][int(i)]
            w = {"yes": 1.0, "partly": 0.5}.get(mark, 0.0)
            for arm in ("A", "B"):
                if item[arm]:
                    got[arm] += w
        if marks.get("marks"):
            seen += 1
        for arm in ("A", "B"):
            hits[arm] += got[arm]
            sits[arm] += got[arm] > 0
    verdict = ("B проходит критерий" if hits["B"] >= 1.5 * hits["A"] and sits["B"] > sits["A"]
               else "B НЕ проходит критерий — патентное направление закрываем")
    line = (f"Ситуаций оценено: {seen}. Полезных находок: A (по смыслу) {hits['A']:.1f}, B (по противоречию) "
            f"{hits['B']:.1f}; ситуаций хотя бы с одной полезной: A {sits['A']}, B {sits['B']}. {verdict}.")
    (DATA / "score.md").write_text(f"# Патенты: поиск по смыслу против поиска по противоречию\n\n{line}\n", encoding="utf-8")
    print(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("label-situations")
    lp = sub.add_parser("label-patents")
    lp.add_argument("--limit", type=int)
    lp.add_argument("--workers", type=int, default=8)
    sub.add_parser("search")
    pg = sub.add_parser("page")
    pg.add_argument("--seed", type=int, default=31)
    sc = sub.add_parser("score")
    sc.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"label-situations": label_situations, "label-patents": label_patents, "search": search,
     "page": page, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
