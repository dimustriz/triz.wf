#!/usr/bin/env python3
"""Collect raw real-world problem situations for a blind method comparison.

Why: textbook TRIZ problems are built backwards from a known solution (and
LLMs have memorised them), so they cannot test a method. What a method must
do is turn a messy real description into the one underlying task. So we need
fresh, raw situations written by people who don't know the answer yet.

Source: recent Stack Exchange questions (CC BY-SA 4.0 — keep the link and
author for attribution). A cheap model filters real situations with an
undesired effect from homework, calculations and "how do I do X in software".

    # held-out evaluation set: most recent 90 days
    python eval/collect_situations.py -o data/eval/test.jsonl --days 90 -n 50 --pages 2
    # training set: older questions, disjoint by date and id
    python eval/collect_situations.py -o data/eval/train.jsonl --days 1100 --skip-days 120 -n 400 --pages 4 --exclude data/eval/test.jsonl
    # creative tasks (text, design, music, photo, fictional worlds), a separate class
    python eval/collect_situations.py --creative -o data/eval/test_creative.jsonl --days 365 -n 20 --pages 2
"""

from __future__ import annotations

import argparse
import html
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from rules import DEFAULT_CHECK_MODEL, Response, _call  # noqa: E402  (also loads .env)

SITES = {
    "engineering": "engineering",
    "diy": "everyday",
    "mechanics": "engineering",
    "electronics": "engineering",
    "woodworking": "everyday",
    "bicycles": "everyday",
    "ux": "product",
    "pm": "business",
    "workplace": "business",
}
CREATIVE_SITES = {
    "writing": "creative",
    "graphicdesign": "creative",
    "music": "creative",
    "photo": "creative",
    "worldbuilding": "creative",
}
API = "https://api.stackexchange.com/2.3/questions"


class Verdict(Response):
    is_situation: bool = Field(
        description=(
            "true — человек описывает реальную ситуацию, в которой что-то работает не так, "
            "как ему нужно (есть нежелательное явление), и ищет, что с этим делать. "
            "false — учебная задача, расчёт по формуле, вопрос о стандарте/терминологии, "
            "«как сделать X в программе», выбор покупки, просьба о справке, а также диагностика "
            "поломки («что сломалось», «что это за деталь», «какой провод фаза») — там ответ надо "
            "найти, а не придумать"
        )
    )
    undesired_effect: str = Field(description="Нежелательное явление одной фразой (если есть)")
    messy: bool = Field(description="Описание сырое: проблема не сформулирована чётко, есть лишние детали или догадки автора")
    conflict: bool = Field(
        description=(
            "Есть затруднение, а не нехватка сведений: очевидные способы не годятся или мешают "
            "друг другу (улучшая одно, ухудшают другое), либо известного решения нет"
        )
    )
    reason: str = Field(description="Одно предложение: почему")


PROMPT = """\
Оцени вопрос с форума: годится ли он как сырая реальная ситуация для проверки
метода постановки задач. Нужны ситуации из жизни, где что-то идёт не так.
"""

PROMPT_CREATIVE = PROMPT + """
Это творческий форум (текст, дизайн, музыка, фото, вымышленные миры). Здесь
нежелательное явление — работа не производит нужного эффекта на читателя,
зрителя или слушателя, или одно требование к ней мешает другому («нужно,
чтобы X, но тогда Y»). Не годятся: вопросы о грамматике, правилах, ценах,
программах и форматах файлов, просьбы оценить готовую работу без затруднения,
а также правдоподобие вымысла («может ли существовать…»), где ответ надо
найти, а не придумать. Не годятся и нетворческие затруднения на творческом
форуме: отношения с заказчиком, обучение и оценка учеников, мотивация и
дисциплина автора, приёмы работы в программе, нотная запись и
транспонирование, техника съёмки и оборудование. is_situation=true только
если затруднение — в самом произведении и его действии на человека, а
решение можно описать и оценить словами, не видя и не слыша результата.
"""


def fetch(site: str, days: int, pages: int, skip_days: int = 0) -> List[dict]:
    """Top-voted questions created between `days` and `skip_days` days ago."""
    now = int(time.time())
    out = []
    for page in range(1, pages + 1):
        q = urlencode({"order": "desc", "sort": "votes", "site": site, "pagesize": 100,
                       "page": page, "fromdate": now - days * 86400, "todate": now - skip_days * 86400,
                       "filter": "withbody"})
        with urlopen(Request(f"{API}?{q}", headers={"Accept-Encoding": "identity"}), timeout=60) as resp:
            data = json.loads(resp.read())
        out += data.get("items", [])
        if not data.get("has_more"):
            break
        time.sleep(1)
    return out


def clean(body: str) -> str:
    text = re.sub(r"<pre>.*?</pre>", " [код] ", body, flags=re.S)
    text = re.sub(r"<img[^>]*>", " [изображение] ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--days", type=int, default=90, help="Oldest question age, days")
    parser.add_argument("--skip-days", type=int, default=0, help="Skip questions newer than this, days")
    parser.add_argument("--exclude", type=Path, nargs="*", default=[], help="Situation files whose ids to skip")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("-n", type=int, default=15, help="Situations to keep")
    parser.add_argument("--model", default=DEFAULT_CHECK_MODEL)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--creative", action="store_true", help="Use creative sites (writing, design, music, ...)")
    parser.add_argument("--sites", nargs="*", help="Only these sites of the chosen set")
    args = parser.parse_args()

    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    exclude = set()
    for path in args.exclude:
        exclude |= {json.loads(line)["id"] for line in path.open(encoding="utf-8")}

    sites, prompt = (CREATIVE_SITES, PROMPT_CREATIVE) if args.creative else (SITES, PROMPT)
    if args.sites:
        sites = {k: v for k, v in sites.items() if k in args.sites}

    def judge(q):
        body = clean(q["body"])
        try:
            return q, body, _call(client, args.model, Verdict, prompt, f"Заголовок: {html.unescape(q['title'])}\n\n{body}")
        except Exception as exc:  # noqa: BLE001
            print(f"skip {q['link']}: {exc}", file=sys.stderr)
            return q, body, None

    pool = []
    for site, mode in sites.items():
        questions = [q for q in fetch(site, args.days, args.pages, args.skip_days)
                     if 300 <= len(clean(q["body"])) <= 4000 and f"{site}-{q['question_id']}" not in exclude]
        kept = 0
        with ThreadPoolExecutor(args.workers) as tp:
            results = list(tp.map(judge, questions))
        for q, body, v in results:
            if v and v.is_situation and v.messy and v.conflict:
                kept += 1
                pool.append({
                    "id": f"{site}-{q['question_id']}", "site": site, "mode": mode,
                    "title": html.unescape(q["title"]), "text": body, "link": q["link"],
                    "author": q["owner"].get("display_name"), "license": q.get("content_license"),
                    "created": time.strftime("%Y-%m-%d", time.gmtime(q["creation_date"])),
                    "undesired_effect": v.undesired_effect,
                })
        print(f"{site}: {len(questions)} questions -> {kept} situations")

    rng = random.Random(args.seed)
    by_mode = {}
    for s in pool:  # creative: all one mode, so balance by site
        by_mode.setdefault(s["site"] if args.creative else s["mode"], []).append(s)
    for group in by_mode.values():
        rng.shuffle(group)
    picked = []
    while len(picked) < args.n and any(by_mode.values()):  # round-robin over modes for variety
        for group in by_mode.values():
            if group and len(picked) < args.n:
                picked.append(group.pop())

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as out:
        for s in picked:
            out.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"{len(pool)} candidates -> {len(picked)} situations -> {args.output}")


if __name__ == "__main__":
    main()
