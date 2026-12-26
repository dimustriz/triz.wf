#!/usr/bin/env python3
"""Does a model find the expert's reframing when told to question the asker's own framing?

In the absolute review (RESULTS 5г) and the plot statements (5в) strong models
missed the real task mostly because they took the asker's framing as given.
For 15 such cases the expert wrote what the real task is. Here a model gets one
aim only — check whether the person states his problem right, and say what the
real task is — and the expert marks whether it matches his reframing.

    python eval/reframe.py gen
    python eval/reframe.py page
    python eval/reframe.py score picks.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cross import DATA as CROSS, MODELS, provider, read, run_jobs  # noqa: E402
from make_lab import WEB, translate_all  # noqa: E402
from run_methods import complete_full  # noqa: E402

DATA = Path("data/eval/reframe")
KEY = DATA / "key.json"
WORKERS = ("gpt", "deepseek")

# The expert's own words (absolute review 5г and plot statements 5в / chat).
REFERENCE = {
    "pm-36002": "Вопрос касается типичного управления поставкой, а проблема — в отсутствии опытного менеджера.",
    "workplace-203889": "Проблемы в самом человеке, раз сложности с отношениями сохраняются от работы к работе.",
    "ux-155785": "Автор скромничает: ему бы хотелось, чтобы коллеги делали правильные оценки и, вероятно, при этом "
                 "признавали его авторитет.",
    "worldbuilding-274201": "Самосохранение регулируется не экономическими стимулами, а применением власти. Автор "
                            "знаком со стимулами для охотников, но забывает о пограничниках и милиции, поэтому "
                            "неправильно ставит задачу.",
    "mechanics-102418": "Задача — чтобы пиломатериалы надёжно закреплялись в кузове пикапа, а не конкретный способ. "
                        "Может, нужна не трещотка, а морские узлы или специально обученные люди.",
    "diy-332104": "Решения нет, поскольку нет задачи, а есть ситуация. Идеально — перенести стиральную машину, "
                  "например, в подвал.",
    "writing-72075": "Автор хотел бы писать ясно, изысканно и ритмично — это почти поэзия. Для начала нужно ясно "
                     "мыслить, потом пойдёт ясное изложение.",
    "workplace-203701": "Вопрос относится к рекрутеру, которого автору спрашивать неудобно. Вопрос психологический.",
    "writing-70425": "Автора интересует объект (подземелье), а не персонажи: как показать объект так, чтобы при этом "
                     "была история с персонажами.",
    "writing-63811": "Автор хочет отправить персонажа в идиллию, где всё хорошо и ничего не происходит по "
                     "определению, и в то же время чтобы там что-то происходило и было плохо — иначе неинтересно.",
    "writing-61277": "Обстоятельства сказочные, значит, и испытания должны быть сказочными, а способ их прохождения "
                     "— скорее эффектным, чем реалистичным.",
    "writing-53120": "Автор свалил вопросы в кучу; из них надо выделить один настоящий.",
    "writing-69246": "По драматической логике героиня должна потерять возможность танцевать и обрести новое "
                     "качество; автору жалко — он отождествляет себя с персонажем и не хочет идти на жертву.",
    "writing-51564": "Автор придумывает невероятное и хочет, чтобы в него поверили: либо герой оставил прежнюю "
                     "сущность так далеко, что это видно из поведения, либо маскируется неумело и выдаёт себя.",
    "writing-53184": "Автору не хватает большого сюжета в целом, а не того, чем занять персонажей после драки.",
}

PROMPT = """Человек описал свою ситуацию так, как сам её понимает. Люди часто ставят себе задачу
неверно: спрашивают о способе вместо цели, о частности вместо целого, о деталях вместо того,
что мешает на самом деле; не видят собственной роли или того, кто реально управляет ситуацией;
иногда задачи нет вовсе, есть лишь ситуация. Твоя единственная цель — проверить, верно ли он
ставит задачу. Не решай её и не давай советов.
Ответь коротко, по-русски, ровно в таком виде:
НАСТОЯЩАЯ ЗАДАЧА: одна-три фразы — в чём на самом деле его задача (или что задачи нет).
ПОЧЕМУ: одна-две фразы — чем это отличается от того, как он поставил её сам.
"""


def situations() -> dict:
    out = {s["id"]: s for s in read(CROSS / "situations.jsonl")}
    out.update({s["id"]: s for s in read(Path("data/eval/plot/situations2.jsonl"))})
    return {sid: out[sid] for sid in REFERENCE}


def gen(args) -> None:
    sits = situations()
    out = DATA / "answers.jsonl"
    done = {(r["id"], r["model_key"]) for r in read(out)}
    jobs = [(s, k, provider(MODELS[k][0])) for s in sits.values() for k in WORKERS if (s["id"], k) not in done]

    def model_id(k):
        mid = MODELS[k][0]
        return mid if mid.startswith("openrouter/") else "openrouter/" + mid

    def work(job):
        s, k, _ = job
        text, usage, served = complete_full(model_id(k), PROMPT, f"{s['title']}\n\n{s['text']}")
        m = re.search(r"НАСТОЯЩАЯ ЗАДАЧА", text or "")
        if not m:
            raise ValueError("no НАСТОЯЩАЯ ЗАДАЧА")
        return {"id": s["id"], "model_key": k, "served_model": served, "answer": text[m.start():].strip(), "usage": usage}

    DATA.mkdir(parents=True, exist_ok=True)
    run_jobs(jobs, work, out, 4)


def page(args) -> None:
    sits = situations()
    rows = {(r["id"], r["model_key"]): r["answer"] for r in read(DATA / "answers.jsonl")}
    rng = random.Random(args.seed)
    tr = translate_all(list(sits.values()), Path("data/eval/translations.json"))
    ids = list(sits)
    rng.shuffle(ids)
    out, key = [], {}
    for n, sid in enumerate(ids, 1):
        order = [k for k in WORKERS if (sid, k) in rows]
        rng.shuffle(order)
        cid = f"f{n:02d}"
        s = sits[sid]
        key[cid] = {"id": sid, "order": order}
        clean = lambda t: re.sub(r"\*\*", "", t).replace("НАСТОЯЩАЯ ЗАДАЧА:", "Настоящая задача:").replace("ПОЧЕМУ:", "Почему:")  # noqa: E731
        out.append({"cid": cid, "title_ru": tr[sid]["title"], "text_ru": tr[sid]["text"], "title": s["title"],
                    "text": s["text"], "link": s["link"], "author": s.get("author"), "license": s.get("license"),
                    "reference": REFERENCE[sid], "options": [clean(rows[(sid, k)]) for k in order]})
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEB / "reframe.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(out)} situations -> {WEB / 'reframe.json'}")


def score(args) -> None:
    key = json.loads(KEY.read_text(encoding="utf-8"))
    picks = json.loads(args.picks.read_text(encoding="utf-8"))
    c = defaultdict(Counter)
    for cid, p in picks.items():
        for i, k in enumerate(key[cid]["order"]):
            mark = (p.get("marks") or {}).get(str(i))
            if mark:
                c[k][mark] += 1
                c["все"][mark] += 1
    names = {"yes": "совпадает", "partly": "частично", "no": "нет"}
    lines = ["# Нашла ли модель настоящую задачу эксперта", ""]
    lines += [f"- {k}: " + ", ".join(f"{names[m]} {cnt[m]}" for m in names) for k, cnt in c.items()]
    (DATA / "score.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen")
    p = sub.add_parser("page")
    p.add_argument("--seed", type=int, default=43)
    s = sub.add_parser("score")
    s.add_argument("picks", type=Path)
    args = parser.parse_args()
    {"gen": gen, "page": page, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
