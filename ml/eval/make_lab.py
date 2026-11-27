#!/usr/bin/env python3
"""Publish evaluation situations to the technical section of the site (web/lab/).

Stack Exchange questions are in English; the reviewer reads Russian. Each
situation gets a Russian translation (cached, so reruns cost nothing) and is
written to web/lab/situations.json, which web/lab/index.html renders for
review. The page keeps the original, the link and the author: the texts are
CC BY-SA and must stay attributed.

    python eval/make_lab.py data/eval/test_creative.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from rules import DEFAULT_CHECK_MODEL, Response, _call  # noqa: E402  (also loads .env)

WEB = Path(__file__).resolve().parents[2] / "web" / "lab"


class Translation(Response):
    title: str = Field(description="Заголовок по-русски")
    text: str = Field(description="Текст вопроса по-русски, полностью, без сокращений и пояснений")


PROMPT = """\
Переведи вопрос с форума на русский язык. Переводи полностью и точно, сохраняя
сбивчивость и догадки автора: это сырой материал, его нельзя улучшать.
Отметки [код] и [изображение] оставь как есть.
"""


def translate_all(situations: list, cache_path: Path, model: str = DEFAULT_CHECK_MODEL, workers: int = 5) -> dict:
    """Russian title/text for every situation, cached by id: {id: {"title", "text"}}."""
    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    todo = [s for s in situations if s["id"] not in cache]

    def translate(s):
        t = _call(client, model, Translation, PROMPT, f"Заголовок: {s['title']}\n\n{s['text']}")
        return s["id"], {"title": t.title, "text": t.text}

    with ThreadPoolExecutor(workers) as tp:
        for sid, tr in tp.map(translate, todo):
            cache[sid] = tr
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(todo)} translated")
    return cache


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", type=Path, nargs="+", help="Situation files (eval/collect_situations.py)")
    parser.add_argument("--cache", type=Path, default=Path("data/eval/translations.json"))
    parser.add_argument("--model", default=DEFAULT_CHECK_MODEL)
    parser.add_argument("--workers", type=int, default=5)
    args = parser.parse_args()

    sets = []
    for path in args.inputs:
        rows = [json.loads(line) for line in path.open(encoding="utf-8")]
        sets.append({"name": path.stem, "situations": rows})
    cache = translate_all([s for st in sets for s in st["situations"]], args.cache, args.model, args.workers)

    for st in sets:
        for s in st["situations"]:
            s["title_ru"], s["text_ru"] = cache[s["id"]]["title"], cache[s["id"]]["text"]
    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / "situations.json").write_text(json.dumps(sets, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{sum(len(st['situations']) for st in sets)} situations -> {WEB / 'situations.json'}")


if __name__ == "__main__":
    main()
