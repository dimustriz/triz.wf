#!/usr/bin/env python3
"""Build the methodology graph: merge repeated ideas and track how each idea
evolved over time.

Postulate: a later statement of the author supersedes an earlier one. For
every idea the node's *current* version is the latest one by article date; all
earlier versions are kept with how each differs from the previous one:

    same      — repetition, no change in meaning
    refined   — clarified or extended, same direction
    changed   — substantially different content
    reversed  — the author's position flipped (endorses ↔ criticizes)
    assessed  — the author first only quoted the idea (reports), later gave
                his own assessment (set deterministically from stances)

Steps:
  1. take verified items (etl/rules.py) and article dates (etl/dates.py);
  2. embed «name. statement» locally (fastembed) and link items whose cosine
     similarity ≥ --threshold into candidate clusters;
  3. a model splits each candidate cluster into groups of the same idea and
     labels each version's relation to the previous one. The model never
     rewrites texts: the current version is the author's own latest wording.

    python etl/graph.py data/rules/pilot2.jsonl -o data/graph/pilot.jsonl --report data/graph/pilot.md
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dates import sort_key  # noqa: E402
from rules import DEFAULT_MODEL, Response, _call, normalize, quote_in_text  # noqa: E402  (also loads .env)

EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
MAX_CLUSTER = 30
UNDATED = "0000"

Relation = Literal["same", "refined", "changed", "reversed"]


class Step(BaseModel):
    member: int = Field(description="Номер версии (кроме самой ранней в группе)")
    relation: Relation = Field(
        description=(
            "Отношение к предыдущей по времени версии в этой группе: "
            "same — повтор без изменения смысла; refined — уточнение/расширение в том же направлении; "
            "changed — содержание существенно изменилось; reversed — только если автор сменил оценку: "
            "раньше утверждал, теперь критикует, или наоборот (возврат к прежней формулировке — это changed)"
        )
    )
    note: str = Field(description="Что именно изменилось — одно предложение; для same — «повтор»")


class Group(BaseModel):
    members: List[int] = Field(description="Номера пунктов, выражающих одну и ту же мысль")
    steps: List[Step] = Field(default_factory=list)


class Grouping(Response):
    groups: List[Group]


GROUP_PROMPT = """\
Перед тобой пункты, извлечённые из работ одного автора, в хронологическом
порядке (номер, дата, источник, позиция автора, формулировка).

1. Раздели их на группы «одна и та же мысль»: один и тот же предмет и одно и то
   же утверждение о нём — возможно, в разных редакциях с течением времени.
   Пункты о разных предметах или с разными утверждениями — в разные группы.
   Одиночные пункты тоже оформи группой из одного элемента.
2. Внутри группы для каждого пункта, кроме самого раннего, укажи отношение к
   предыдущему по времени пункту этой группы и что изменилось.

Не используй внешние знания и не переписывай формулировки.
"""


def load_items(paths: List[Path], dates: dict) -> List[dict]:
    items = []
    for path in paths:
        with path.open(encoding="utf-8") as fh:
            for row in map(json.loads, fh):
                meta = dates.get(row["file"], {})
                for n, item in enumerate(row["items"]):
                    if not item["verified"]:
                        continue
                    items.append({
                        **item,
                        "id": f"{row['file']}#{row['chunk']}#{n}",
                        "file": row["file"],
                        "title": row["title"],
                        "author": row.get("author", "self"),
                        "chunk": row["chunk"],
                        "date": meta.get("date", UNDATED),
                        "date_source": meta.get("source"),
                        "order": meta.get("order") or "",
                    })
    return items


def chrono(item: dict):
    return (sort_key(item["date"]), item["order"], item["file"], item["chunk"])


def embed(texts: List[str], cache_dir: Path = Path("data/cache")):
    """Normalised embeddings, cached on disk by content hash."""
    import hashlib

    import numpy as np

    key = hashlib.sha256(("\n".join([EMBED_MODEL, *texts])).encode()).hexdigest()[:16]
    cache = cache_dir / f"emb-{key}.npy"
    if cache.exists():
        return np.load(cache)

    from fastembed import TextEmbedding

    model = TextEmbedding(EMBED_MODEL)
    vecs = np.array(list(model.embed(texts, batch_size=64)), dtype="float64")
    if not np.isfinite(vecs).all():
        raise ValueError("embedding model returned non-finite values")
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    np.save(cache, vecs)
    return vecs


def candidate_clusters(vecs, threshold: float, block: int = 1024) -> List[List[int]]:
    """Connected components of the similarity graph; oversized ones are re-split tighter.

    Similarities are computed block by block so memory stays O(block × n).
    """
    import numpy as np

    vecs = vecs.astype("float32")

    def components(idx: List[int], thr: float) -> List[List[int]]:
        sub = vecs[idx]
        parent = list(range(len(idx)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for start in range(0, len(idx), block):
            sim = sub[start : start + block] @ sub.T
            rows, cols = np.where(sim >= thr)
            for r, c in zip(rows + start, cols):
                if c > r:
                    parent[find(r)] = find(c)
        groups = defaultdict(list)
        for i in range(len(idx)):
            groups[find(i)].append(idx[i])
        out = []
        for g in groups.values():
            if len(g) > MAX_CLUSTER and thr < 0.99:
                out += components(g, thr + 0.02)
            else:
                out.append(g)
        return out

    return components(list(range(len(vecs))), threshold)


def split_cluster(client, model: str, members: List[dict]) -> List[dict]:
    """Ask the model for same-idea groups; returns [{members: [...], steps: {idx: Step}}]."""
    listing = "\n\n".join(
        f"[{i}] {m['date']} · «{m['title'][:60]}» · {m['stance']}\n{m['name']}: {m['statement']}"
        for i, m in enumerate(members)
    )
    result = _call(client, model, Grouping, GROUP_PROMPT, listing)
    seen, groups = set(), []
    for g in result.groups:
        idx = sorted({i for i in g.members if 0 <= i < len(members) and i not in seen})
        if not idx:
            continue
        seen.update(idx)
        groups.append({"members": idx, "steps": {s.member: s for s in g.steps}})
    groups += [{"members": [i], "steps": {}} for i in range(len(members)) if i not in seen]
    return groups


def text_unchanged(prev: dict, cur: dict, texts: dict) -> bool:
    """True if the author's wording did not change between the two sources:
    every quote of each version occurs verbatim in the other version's text.
    Then any difference between the versions comes from extraction, not from
    the author, and cannot be evolution."""
    a, b = texts.get(prev["file"]), texts.get(cur["file"])
    if a is None or b is None:
        return False
    return all(quote_in_text(q, a) for q in cur["quotes"]) and all(quote_in_text(q, b) for q in prev["quotes"])


def make_node(members: List[tuple], steps: dict, texts: dict | None = None) -> dict:
    """members are chronological (local index, item); texts: file → normalized text.

    Evolution is only possible where the source text changed:
    - versions from the same article are repetitions («same»);
    - versions whose quotes occur verbatim in each other's sources are «same»
      whatever the model said (e.g. the same entry in two reference editions);
    - otherwise the model's relation stands, corrected by stance rules.
    The current version is the most complete statement from the latest article.
    """
    texts = texts or {}
    versions, relations = [], []
    for k, (local, m) in enumerate(members):
        step = steps.get(local) if k else None
        rel, note = (step.relation, step.note) if step else (("same", None) if k else (None, None))
        if k and m["file"] == members[k - 1][1]["file"]:
            rel, note = "same", "повтор в том же тексте"
        elif k and text_unchanged(members[k - 1][1], m, texts):
            rel, note = "same", "текст автора не изменился"
        elif k and members[k - 1][1]["stance"] == "reports" and m["stance"] in ("endorses", "criticizes"):
            # the author first only quoted the idea, later gave his own assessment
            rel, note = "assessed", note or "появилась оценка автора"
        elif rel == "reversed" and {m["stance"], members[k - 1][1]["stance"]} != {"endorses", "criticizes"}:
            rel = "changed"  # a position flip needs endorses ↔ criticizes; otherwise it's a content change
        if k:
            relations.append(rel)
        versions.append({
            "id": m["id"], "date": m["date"], "date_source": m["date_source"],
            "file": m["file"], "title": m["title"], "author": m.get("author", "self"), "stance": m["stance"],
            "statement": m["statement"], "quotes": m["quotes"],
            "relation": rel, "note": note,
        })
    own = [m for _, m in members if m.get("author", "self") == "self"] or [m for _, m in members]
    latest_file = own[-1]["file"]  # the postulate applies to the author's own statements
    cur = max((m for m in own if m["file"] == latest_file), key=lambda m: len(m["statement"]))
    if "reversed" in relations:
        status = "reversed"
    elif "assessed" in relations:
        status = "assessed"
    elif "changed" in relations:
        status = "evolved"
    elif "refined" in relations:
        status = "refined"
    else:
        status = "stable"
    return {
        "id": cur["id"], "kind": cur["kind"], "stance": cur["stance"], "name": cur["name"],
        "statement": cur["statement"], "quotes": cur["quotes"], "condition": cur.get("condition"),
        "action": cur.get("action"), "steps": cur.get("steps") or [], "terms": cur.get("terms") or [],
        "source": {"file": cur["file"], "title": cur["title"], "date": cur["date"]},
        "status": status, "n_versions": len(versions),
        "n_sources": len({v["file"] for v in versions}), "versions": versions,
    }


def report(nodes: List[dict], path: Path) -> None:
    status_titles = {
        "reversed": "Позиция автора изменилась", "assessed": "Появилась оценка автора",
        "evolved": "Мысль существенно изменилась",
        "refined": "Мысль уточнялась", "stable": "Повторялась без изменений",
    }
    rel_titles = {"same": "повтор", "refined": "уточнение", "changed": "изменение",
                  "reversed": "смена позиции", "assessed": "появилась оценка"}
    counts = Counter(n["status"] for n in nodes)
    lines = [
        "# Граф методологии: эволюция мысли",
        "",
        f"Узлов: **{len(nodes)}**, из них с несколькими версиями: "
        f"**{sum(n['n_versions'] > 1 for n in nodes)}**. "
        + ", ".join(f"{status_titles[s].lower()}: {counts[s]}" for s in status_titles),
        "",
        "Действующая версия — самая поздняя (постулат). Ниже — только узлы с историей.",
        "≈ — дата приблизительная. «Смена позиции» всегда требует проверки человеком.",
        "",
    ]
    for status in ("reversed", "assessed", "evolved", "refined", "stable"):
        group = [n for n in nodes if n["status"] == status and n["n_versions"] > 1]
        if not group:
            continue
        lines += [f"## {status_titles[status]} ({len(group)})", ""]
        for n in sorted(group, key=lambda n: -n["n_versions"]):
            lines += [f"### {n['name']}", "", f"**Действует ({n['source']['date']}, {n['source']['title'][:60]}):** {n['statement']}", ""]
            for v in n["versions"]:
                rel = f" — *{rel_titles[v['relation']]}:* {v['note']}" if v["relation"] else ""
                approx = " ≈" if v["date_source"] and v["date_source"].startswith("seq") else ""
                lines.append(f"- `{v['date']}{approx}` {v['title'][:50]} · {v['stance']}{rel}")
                if v["relation"] in ("changed", "reversed", "assessed") or v is n["versions"][0]:
                    lines.append(f"  > {v['statement']}")
            lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", type=Path, nargs="+", help="etl/rules.py outputs")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--dates", type=Path, default=Path("data/dates.json"))
    parser.add_argument("--articles", type=Path, default=Path("data/articles.jsonl"), help="Source texts, to detect unchanged wording")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--threshold", type=float, default=0.80, help="Cosine similarity to link candidates")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--dry-run", action="store_true", help="Only show candidate clusters")
    args = parser.parse_args()

    dates = json.loads(args.dates.read_text(encoding="utf-8"))
    with args.articles.open(encoding="utf-8") as fh:
        texts = {rec["file"]: normalize(rec["text"]) for rec in map(json.loads, fh)}
    items = sorted(load_items(args.inputs, dates), key=chrono)
    undated = sum(i["date"] == UNDATED for i in items)
    print(f"{len(items)} verified items ({undated} undated)")

    vecs = embed([f"{i['name']}. {i['statement']}" for i in items])
    clusters = candidate_clusters(vecs, args.threshold)
    multi = [c for c in clusters if len(c) > 1]
    sizes = Counter(min(len(c), 10) for c in multi)
    print(f"candidate clusters: {len(multi)} with ≥2 items (sizes: {dict(sorted(sizes.items()))}), "
          f"{len(clusters) - len(multi)} singletons")
    if args.dry_run:
        for c in sorted(multi, key=len, reverse=True)[:10]:
            print("\n--", len(c))
            for i in sorted(c)[:8]:
                print(f"   {items[i]['date']} {items[i]['name'][:90]}")
        return

    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)

    def process(cluster: List[int]) -> List[dict]:
        members = [items[i] for i in sorted(cluster)]  # items are chronological
        if len(members) == 1:
            return [make_node([(0, members[0])], {}, texts)]
        try:
            groups = split_cluster(client, args.model, members)
        except Exception as exc:  # noqa: BLE001 - fall back to unmerged nodes
            print(f"fail cluster of {len(members)}: {exc}", file=sys.stderr)
            return [make_node([(0, m)], {}, texts) for m in members]
        return [make_node([(i, members[i]) for i in g["members"]], g["steps"], texts) for g in groups]

    with ThreadPoolExecutor(args.workers) as pool:
        nodes = [n for batch in pool.map(process, clusters) for n in batch]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as out:
        for node in nodes:
            out.write(json.dumps(node, ensure_ascii=False) + "\n")
    status = Counter(n["status"] for n in nodes)
    print(f"{len(items)} items -> {len(nodes)} nodes {dict(status)} -> {args.output}")
    if args.report:
        report(nodes, args.report)
        print(f"report -> {args.report}")


if __name__ == "__main__":
    main()
