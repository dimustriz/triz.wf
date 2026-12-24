#!/usr/bin/env python3
"""Decisive check: plot turns — plain request vs the author's mechanism.

Models go for the most expected continuation; in a plot the expected is the
defect. The author (w101, 2002) names a mechanism for the unexpected-but-logical:
a character «случайно угодил одновременно в две конкурирующие структуры, и
потенциал одной оказался выше», and unpredictability is what breaks plans
«построенные … на линейной экстраполяции».

  P0 — «предложи поворот» (plain);
  P1 — write the most expected continuation first (hidden from the reader), forbid
       it, build the turn through competing structures out of what the premise
       already contains.

Both return the same block (≈150 words). Reviewed blind at /lab/blind?set=plot
for «неожиданнее» and «логичнее».

    python eval/plot.py collect -o data/eval/plot/situations.jsonl
    python eval/plot.py gen     -o data/eval/plot/answers.jsonl
    python eval/plot.py page
    python eval/plot.py score picks.json
"""

from __future__ import annotations

import argparse
import html
import json
import random
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from rules import DEFAULT_CHECK_MODEL, Response, _call  # noqa: E402  (also loads .env)
from collect_situations import clean  # noqa: E402
from cross import MODELS, read, run_jobs, provider  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402
from run_methods import complete_full  # noqa: E402

DATA = Path("data/eval/plot")
KEY = DATA / "key.json"
API = "https://api.stackexchange.com/2.3/search/advanced"

FORMAT = """
Ответь только поворотом сюжета — один абзац, 100–150 слов, по-русски: что происходит,
почему это неизбежно вытекает из уже заложенного в замысле, и что меняется для героя.
Без заголовков, вступлений и пояснений своего метода. Начни ответ строкой «ПОВОРОТ».
"""

P0 = """Ты опытный литературный редактор. Автор описал свой замысел и место, где сюжет
застрял или стал предсказуемым. Предложи поворот сюжета.""" + FORMAT

P1 = """Ты опытный литературный редактор. Автор описал свой замысел и место, где сюжет
застрял или стал предсказуемым. Работай так:
1. Напиши самое ожидаемое продолжение — то, что первым придёт в голову и автору, и
   читателю. Оно запрещено: дальше его не используй ни целиком, ни частями.
2. Найди в замысле группы, силы или интересы (семья, власть, долг, деньги, любовь,
   закон, тайна…), между которыми герой может оказаться одновременно. Поворот строится
   так: герой случайно попадает сразу в две конкурирующие структуры, и сила одной
   оказывается выше — поступок героя объясняется этим, а не его личным решением.
3. Поворот должен ломать планы, построенные на линейном продолжении, но вытекать из
   того, что уже есть в замысле (не новый deus ex machina): нежелательное для героя
   явление → средство его устранения → новая ситуация → новое нежелательное явление.
Шаги 1–2 запиши кратко, затем""" + FORMAT.replace("\nОтветь только", "\nв конце ответь").replace(
    "Начни ответ строкой «ПОВОРОТ».", "Этот последний абзац начни строкой «ПОВОРОТ».")

PROMPTS = {"P0": P0, "P1": P1}


class Kind(Response):
    kind: str = Field(description=(
        "turn — автор спрашивает, что должно произойти дальше в ЕГО сюжете, как развернуть, повернуть "
        "или развязать конкретную сюжетную ситуацию; motivation — почему герой поступает так, слабая "
        "мотивация персонажа или антагониста; attention — удержание интереса, темп, предсказуемость, "
        "крючки, ожидания читателя; craft — общий вопрос о приёмах, структуре, терминах, правилах"))
    reason: str = Field(description="Одно предложение: почему")


KIND_PROMPT = "Определи, о чём на самом деле спрашивает автор вопроса с форума писателей."


class Fit(Response):
    fits: bool = Field(description=(
        "true — автор описывает СВОЙ конкретный замысел (героев, ситуацию, что уже происходит) и "
        "застрял: не знает, что должно произойти дальше, как развернуть или повернуть сюжет, или "
        "боится, что сюжет предсказуем. false — общий вопрос о ремесле, терминах, жанрах, публикации, "
        "грамматике, мотивации; вопрос без описания своего замысла; просьба оценить готовый текст"))
    premise_ok: bool = Field(description="Описания замысла хватает, чтобы предложить конкретный поворот")
    reason: str = Field(description="Одно предложение: почему")


FIT_PROMPT = "Оцени вопрос с форума писателей: годится ли он как задача «предложить поворот сюжета»."


def turn_part(text: str) -> str:
    m = re.search(r"(?m)^\W*ПОВОРОТ\W*", text or "")
    body = text[m.end():] if m else ""
    return body.strip()


def fetch_questions(pages: int) -> list:
    """writing.SE questions by plot tags and by phrases of someone stuck in their own story."""
    seen, out = set(), []
    queries = [{"tagged": t} for t in ("plot", "plot-twist", "plot-holes", "story-structure", "plot-development",
                                       "writers-block", "novel", "fiction", "outlining")]
    queries += [{"q": q} for q in ("what should happen next", "stuck in my story", "don't know what happens next",
                                   "how do I get my character", "where to go from here", "plot is stuck",
                                   "how should my story continue", "need a way for my character")]
    for extra in queries:
        for page in range(1, pages + 1):
            q = urlencode({"order": "desc", "sort": "votes", "site": "writing", "pagesize": 100, "page": page,
                           "filter": "withbody", **extra})
            try:
                with urlopen(Request(f"{API}?{q}", headers={"Accept-Encoding": "identity"}), timeout=60) as resp:
                    data = json.loads(resp.read())
            except Exception as exc:  # noqa: BLE001
                print(f"skip query {extra}: {exc}", file=sys.stderr)
                break
            for it in data.get("items", []):
                body = clean(it["body"])
                if it["question_id"] not in seen and 400 <= len(body) <= 4000:
                    seen.add(it["question_id"])
                    out.append((it, body))
            time.sleep(1)
            if not data.get("has_more"):
                break
    return out


def collect(args) -> None:
    """Keep only questions that describe the author's own story and ask what should happen in it."""
    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    questions = fetch_questions(args.pages)
    print(f"{len(questions)} questions fetched", flush=True)

    def judge(item):
        it, body = item
        text = f"Заголовок: {html.unescape(it['title'])}\n\n{body}"
        try:
            fit = _call(client, args.model, Fit, FIT_PROMPT, text)
            if not (fit.fits and fit.premise_ok):
                return it, body, None
            return it, body, _call(client, args.model, Kind, KIND_PROMPT, text)
        except Exception as exc:  # noqa: BLE001
            print(f"skip {it['link']}: {str(exc)[:150]}", file=sys.stderr)
            return it, body, None

    with ThreadPoolExecutor(5) as tp:
        judged = list(tp.map(judge, questions))
    pool = [{"id": f"writing-{it['question_id']}", "site": "writing", "mode": "plot",
             "title": html.unescape(it["title"]), "text": body, "link": it["link"],
             "author": it["owner"].get("display_name"), "license": it.get("content_license"),
             "created": time.strftime("%Y-%m-%d", time.gmtime(it["creation_date"])),
             "kind": k.kind.strip().lower(), "kind_reason": k.reason}
            for it, body, k in judged if k and k.kind.strip().lower() == "turn"]
    random.Random(args.seed).shuffle(pool)
    DATA.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as out:
        for s in pool[: args.n]:
            out.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"{len(questions)} questions -> {len(pool)} ask for a turn -> {min(len(pool), args.n)} -> {args.output}")


def classify(args) -> None:
    """Tag what each situation actually asks: a turn, motivation, attention or general craft."""
    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    rows = read(args.situations)

    def work(s):
        v = _call(client, args.model, Kind, KIND_PROMPT, f"Заголовок: {s['title']}\n\n{s['text']}")
        return dict(s, kind=v.kind.strip().lower(), kind_reason=v.reason)

    with ThreadPoolExecutor(5) as tp:
        rows = list(tp.map(work, rows))
    args.situations.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    for r in rows:
        print(f"{r['kind']:10} {r['title'][:80]}")


def gen(args) -> None:
    situations = read(args.situations)
    done = {(r["id"], r["model_key"], r["method"]) for r in read(args.output)}
    jobs = [(s, k, m, provider(MODELS[k][0])) for s in situations for k in args.models for m in PROMPTS
            if (s["id"], k, m) not in done]

    def model_id(k):
        mid = MODELS[k][0]
        return mid if mid.startswith("openrouter/") else "openrouter/" + mid

    def work(job):
        s, k, m, _ = job
        text, usage, served = complete_full(model_id(k), PROMPTS[m], f"{s['title']}\n\n{s['text']}")
        turn = turn_part(text) or (text.strip() if m == "P0" else "")  # P0 is only the turn anyway
        if len(turn) < 100:
            raise ValueError("no ПОВОРОТ block")
        return {"id": s["id"], "model_key": k, "method": m, "served_model": served,
                "answer": text, "final": turn, "usage": usage}

    run_jobs(jobs, work, args.output, args.workers)


def page(args) -> None:
    rows = {(r["id"], r["model_key"], r["method"]): r["final"] for r in read(args.answers)}
    situations = read(args.situations)
    rng = random.Random(args.seed)
    tr = translate_all(situations, Path("data/eval/translations.json"))
    out, key = [], {}
    models = sorted({k for _, k, _ in rows})
    for n, s in enumerate(situations, 1):
        k = models[n % len(models)]
        if (s["id"], k, "P0") not in rows or (s["id"], k, "P1") not in rows:
            continue
        first, second = ("P0", "P1") if rng.random() < 0.5 else ("P1", "P0")
        pid = f"r{n:02d}"
        key[pid] = {"id": s["id"], "model_key": k, "first": first, "second": second}
        out.append({"pid": pid, "title_ru": tr[s["id"]]["title"], "text_ru": tr[s["id"]]["text"], "title": s["title"],
                    "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                    "a1": rows[(s["id"], k, first)], "a2": rows[(s["id"], k, second)],
                    "criteria": [{"id": "surprise", "label": "Неожиданнее"}, {"id": "logic", "label": "Логичнее"},
                                 {"id": "overall", "label": "В целом лучше"}]})
    key_path = DATA / f"key-{args.name}.json"
    key_path.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / f"blind-{args.name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(out)} pairs -> {WEB / f'blind-{args.name}.json'}; key -> {key_path}")


def statements_page(args) -> None:
    """Problem statements (cross.py gen --stage statement) for the plot questions, three methods side by side."""
    from statements import tidy_statement

    rows = defaultdict(dict)
    for r in read(args.answers):
        rows[r["id"]][r["method"]] = r["final"]
    situations = [s for s in read(args.situations) if len(rows[s["id"]]) == 3]
    rng = random.Random(args.seed)
    tr = translate_all(situations, Path("data/eval/translations.json"))
    out, key = [], {}
    for n, s in enumerate(situations, 1):
        order = ["A", "Б", "В"]
        rng.shuffle(order)
        cid = f"w{n:02d}"
        key[cid] = {"id": s["id"], "order": order}
        out.append({"cid": cid, "title_ru": tr[s["id"]]["title"], "text_ru": tr[s["id"]]["text"], "title": s["title"],
                    "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                    "options": [tidy_statement(rows[s["id"]][m]) for m in order]})
    (DATA / "key-statements.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "statements-plot.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(out)} situations -> {WEB / 'statements-plot.json'}")


def statements_score(args) -> None:
    key = json.loads((DATA / "key-statements.json").read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    c, none = defaultdict(lambda: [0, 0]), 0
    for cid, p in picks.items():
        none += bool(p.get("none"))
        for i, m in enumerate(key[cid]["order"]):
            c[m][0] += p.get("best") == i
            c[m][1] += p.get("worst") == i
    line = "; ".join(f"{m}: лучшая {b}, худшая {w}" for m, (b, w) in sorted(c.items())) + f"; все мимо: {none}"
    (DATA / "statements_score.md").write_text(f"# Постановка сюжетных задач\n\n{line}\n", encoding="utf-8")
    print(line)


def score(args) -> None:
    key = json.loads((DATA / f"key-{args.name}.json").read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    tally = defaultdict(lambda: defaultdict(int))
    for pid, p in picks.items():
        k = key[pid]
        crits = {"overall": "bad"} if p.get("pick") == "bad" else (p.get("criteria") or {"overall": p.get("pick")})
        for crit, pick in crits.items():
            who = {"1": k["first"], "2": k["second"]}.get(pick, {"tie": "равно", "bad": "оба мимо"}.get(pick))
            if who:
                tally[crit][who] += 1
    lines = ["# Повороты сюжета: P0 (просто) против P1 (ожидаемое запрещено + конкурирующие структуры)", ""]
    lines += [f"- {c}: " + ", ".join(f"{w} {n}" for w, n in sorted(t.items())) for c, t in tally.items()]
    (DATA / "score.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("-o", "--output", type=Path, default=DATA / "situations2.jsonl")
    c.add_argument("-n", type=int, default=20)
    c.add_argument("--pages", type=int, default=2)
    c.add_argument("--model", default=DEFAULT_CHECK_MODEL)
    c.add_argument("--seed", type=int, default=1)
    g = sub.add_parser("gen")
    g.add_argument("--situations", type=Path, default=DATA / "situations2.jsonl")
    g.add_argument("-o", "--output", type=Path, default=DATA / "answers.jsonl")
    g.add_argument("--models", nargs="+", default=["gpt", "deepseek"])
    g.add_argument("--workers", type=int, default=4)
    k = sub.add_parser("classify")
    k.add_argument("--situations", type=Path, default=DATA / "situations.jsonl")
    k.add_argument("--model", default=DEFAULT_CHECK_MODEL)
    p = sub.add_parser("page")
    p.add_argument("--situations", type=Path, default=DATA / "situations2.jsonl")
    p.add_argument("--answers", type=Path, default=DATA / "answers.jsonl")
    p.add_argument("--seed", type=int, default=29)
    p.add_argument("--name", default="plot2", help="Page set: /lab/blind?set=<name>")
    s = sub.add_parser("score")
    s.add_argument("picks", type=Path)
    s.add_argument("--name", default="plot2")
    st = sub.add_parser("statements", help="Statement page for the plot questions")
    st.add_argument("--situations", type=Path, default=DATA / "situations2.jsonl")
    st.add_argument("--answers", type=Path, default=DATA / "statements.jsonl")
    st.add_argument("--seed", type=int, default=37)
    ss = sub.add_parser("statements-score")
    ss.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"statements": statements_page, "statements-score": statements_score, "collect": collect, "classify": classify, "gen": gen, "page": page, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
