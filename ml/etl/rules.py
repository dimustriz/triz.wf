#!/usr/bin/env python3
"""ETL: extract atomic methodology items (concepts, rules, procedures) from
articles into strict pydantic schemas, grounded by verbatim quotes.

Every extracted item must carry quotes copied verbatim from the source text.
Quotes are verified against the article after normalisation (case, ё/е,
quote/dash styles, whitespace broken by the legacy HTML). A second pass by a
different model then checks that the quotes actually support each statement
and that the author's stance (endorses / criticizes / reports) is right.
Only ``verified`` items with ``stance=endorses`` describe the author's own
method; ``criticizes`` items are examples of errors for the critic. Items failing
either check are kept but flagged ``verified=false`` so that downstream
synthesis only builds on what the author actually wrote.

Usage::

    cp .env.example .env   # and put DEEPSEEK_API_KEY=... there
    python etl/rules.py --title "С108." --title "16-е" -o data/rules/pilot.jsonl
    python etl/rules.py --title "С108." --dry-run   # plan only, no API calls

Any litellm model id works via ``--model`` or ``TEACHER_MODEL``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable, Iterator, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator


def load_env(path: Path = Path(__file__).resolve().parents[1] / ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines; real environment wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


load_env()
# Accept common spellings of provider keys (litellm expects OPENROUTER_API_KEY).
for _alias, _name in (("OPEN_ROUTER_API_KEY", "OPENROUTER_API_KEY"),):
    if os.environ.get(_alias) and not os.environ.get(_name):
        os.environ[_name] = os.environ[_alias]

DEFAULT_MODEL = os.environ.get("TEACHER_MODEL", "deepseek/deepseek-v4-pro")
# A different model checks the extraction, so the two don't share blind spots.
DEFAULT_CHECK_MODEL = os.environ.get("CHECK_MODEL", "deepseek/deepseek-flash")
CHUNK_CHARS = 12_000
OVERLAP_CHARS = 800

ItemKind = Literal["concept", "principle", "rule", "diagnostic", "procedure"]
Stance = Literal["endorses", "criticizes", "reports"]


class MethodItem(BaseModel):
    kind: ItemKind = Field(
        description=(
            "concept — термин и его определение у автора; "
            "principle — общее утверждение/закономерность; "
            "rule — «если условие, то следствие/действие»; "
            "diagnostic — признак, по которому распознаётся состояние или уровень; "
            "procedure — последовательность шагов анализа или действия"
        )
    )
    stance: Stance = Field(
        description=(
            "Позиция автора по отношению к формулировке: "
            "endorses — автор сам это утверждает и считает верным; "
            "criticizes — автор приводит это, чтобы опровергнуть или указать на ошибку; "
            "reports — автор пересказывает чужой взгляд/общепринятое без оценки"
        )
    )
    name: str = Field(description="Короткое название в терминологии автора")
    statement: str = Field(
        description=(
            "Суть в 1–3 предложениях, терминами автора, без внешних знаний. "
            "Для criticizes — что именно утверждается и в чём, по автору, ошибка"
        )
    )
    condition: Optional[str] = Field(
        default=None, description="Для rule/diagnostic: когда применимо"
    )
    action: Optional[str] = Field(
        default=None, description="Для rule: что следует / что делать"
    )
    steps: List[str] = Field(default_factory=list, description="Для procedure: шаги")
    terms: List[str] = Field(
        default_factory=list, description="Ключевые термины автора, на которые опирается"
    )
    quotes: List[str] = Field(
        min_length=1,
        description=(
            "1–3 ДОСЛОВНЫЕ цитаты из текста, подтверждающие пункт. "
            "Для criticizes — включая цитату с оценкой автора. "
            "Копировать символ в символ; пропуски внутри цитаты обозначать «…»"
        ),
    )


class Response(BaseModel):
    """Top-level response schema; tolerates the model wrapping its tool
    arguments in an extra {"arguments": {...}} layer (seen with DeepSeek)."""

    @model_validator(mode="before")
    @classmethod
    def _unwrap(cls, data):
        if isinstance(data, dict) and set(data) == {"arguments"}:
            inner = data["arguments"]
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except ValueError:
                    return data
            if isinstance(inner, dict):
                return inner
        return data


class ChunkExtraction(Response):
    items: List[MethodItem]


SupportLevel = Literal["supported", "partial", "unsupported"]


class SupportVerdict(BaseModel):
    index: int = Field(description="Номер пункта из списка")
    verdict: SupportLevel = Field(
        description=(
            "supported — цитаты целиком подтверждают формулировку; "
            "partial — формулировка добавляет то, чего в цитатах нет, или обобщает сверх них; "
            "unsupported — цитаты говорят о другом или противоречат"
        )
    )
    stance_ok: bool = Field(
        description=(
            "Верно ли указана позиция автора (stance) с учётом всего фрагмента, "
            "включая продолжение мысли: «в действительности…», «пояснения», «ошибка» и т. п."
        )
    )
    reason: str = Field(description="Одно предложение: почему")


class SupportCheck(Response):
    verdicts: List[SupportVerdict]


SYSTEM_PROMPT = """Ты извлекаешь методологию автора из его статьи в строгую структуру.

Что извлекать — только то, что пригодится для анализа задачи или проверки
решения по методу автора:
- определения ключевых понятий в трактовке автора;
- закономерности и принципы, на которые автор опирается;
- правила «если — то», диагностические признаки, процедуры (целиком, все шаги
  одной процедуры — в одном пункте, не дроби их);
- взгляды, которые автор критикует, вместе с его оценкой — это примеры ошибок.

Что пропускать: попутные замечания и мелкие факты, исторические экскурсы и
биографию, ссылки на литературу, служебные утверждения о самом тексте (о
справочнике, редакциях, структуре статьи, целях публикации).

Правила:
- Позиция автора (stance) определяется по всему фрагменту. Автор часто
  приводит чужое определение или распространённый взгляд, а затем опровергает
  его («в действительности…», «пояснения», «это ошибка»). Такой пункт — criticizes,
  а формулировка должна передавать и сам взгляд, и возражение автора.
  Никогда не выдавай опровергаемое за позицию автора.
- Если автор лишь приводит чужую или классическую формулировку («в классической
  формулировке он гласит…», «принято считать…», «по Альтшуллеру…») и в этом
  фрагменте не даёт ей своей оценки — это reports, а не endorses. endorses —
  только когда автор сам утверждает или явно соглашается.
- Никаких внешних знаний о ТРИЗ, менеджменте или «общепринятых» трактовках.
- Сохраняй терминологию автора (СРС, гомеостат, надбиологический организм,
  дерево процессов и т. п.). Не заменяй её привычным жаргоном.
- Каждый пункт подтверждай дословными цитатами из фрагмента — символ в символ.
  Если цитату нельзя привести дословно, не извлекай пункт.
- Формулировка не должна говорить больше, чем сказано в цитатах.
- Тип выбирай строго: rule — только если в тексте есть явное условие и
  следствие/действие (заполни condition и action); иначе это principle.
  procedure — только если у автора есть последовательность шагов (заполни steps).
- Одно утверждение — один пункт.
- Если во фрагменте нет методологического содержания, верни пустой список.
"""

CHECK_PROMPT = """Ты строгий проверяющий. Для каждого пункта:
1. verdict — подтверждают ли приведённые цитаты его формулировку (подтверждением
   считаются сами цитаты, фрагмент — только для контекста);
2. stance_ok — верно ли указана позиция автора, с учётом всего фрагмента.
   Если автор дальше опровергает или поправляет утверждение, а пункт помечен
   endorses или reports, — stance_ok = false. Если автор только приводит чужую
   или классическую формулировку без своей оценки, а пункт помечен endorses, —
   stance_ok = false.
Не используй внешние знания. Верни вердикт для каждого пункта по его номеру.
"""


def normalize_kind(item: MethodItem) -> MethodItem:
    """Enforce kind invariants the model sometimes ignores."""
    if item.kind == "rule" and not (item.condition and item.action):
        item.kind = "principle"
    if item.kind == "procedure" and len(item.steps) < 2:
        item.kind = "principle"
    return item

_QUOTES = str.maketrans({c: '"' for c in "«»“”„‟'’‘"})
_DASHES = str.maketrans({c: "-" for c in "–—‒―−"})


def normalize(text: str) -> str:
    """Canonical form for verbatim-quote matching."""
    text = text.replace("\u00ad", "").replace("\u00a0", " ")
    text = re.sub(r"([«“„])\s+", r"\1", text)
    text = re.sub(r"\s+([»”])", r"\1", text)
    text = text.lower().replace("ё", "е").translate(_QUOTES).translate(_DASHES)
    text = text.replace("…", "...")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text.strip()


def quote_in_text(quote: str, norm_text: str) -> bool:
    """True if all ellipsis-separated parts of the quote occur in order.

    Falls back to a whitespace-insensitive match: the legacy HTML splits
    drop caps and inline tags mid-word ("А\\nлгоритм"), which models rejoin.
    """
    parts = [p.strip(" .,;:") for p in normalize(quote).split("...")]
    parts = [p for p in parts if p]
    if not parts:
        return False
    if _parts_in_order(parts, norm_text):
        return True
    squash = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
    return _parts_in_order([squash(p) for p in parts], squash(norm_text))


def _parts_in_order(parts: List[str], text: str) -> bool:
    pos = 0
    for part in parts:
        idx = text.find(part, pos)
        if idx < 0:
            return False
        pos = idx + len(part)
    return True


def flatten(text: str) -> str:
    """Rejoin lines broken by inline HTML tags into readable prose."""
    text = re.sub(r"\s*\n\s*", " ", text)
    return re.sub(r"\s+([,.;:!?)»])", r"\1", text)


def chunks(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> Iterator[str]:
    """Split on sentence boundaries into ~size-char windows with overlap."""
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind(". ", start + size // 2, end)
            if cut > 0:
                end = cut + 1
        yield text[start:end].strip()
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)


def load_articles(path: Path, titles: Iterable[str], files: Iterable[str], include_others: bool = False) -> List[dict]:
    titles, files = list(titles), set(files)
    selected, seen = [], set()
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("author") == "other" and not include_others:
                continue  # other people's texts are context, not the author's method
            if rec["file"] in files or any(t in rec["title"] for t in titles):
                key = (rec["title"], rec["chars"])
                if key in seen:  # the mirror contains exact duplicate pages
                    continue
                seen.add(key)
                selected.append(rec)
    return selected


def _call(client, model: str, response_model, system: str, user: str, raw: bool = False):
    """Structured call. With raw=True returns (result, completion) so callers can
    record which model the server actually used."""
    extra = {}
    if model.startswith("deepseek/"):
        # Thinking mode (DeepSeek default) rejects the forced tool_choice instructor uses.
        extra["extra_body"] = {"thinking": {"type": "disabled"}}
    elif model.startswith("openrouter/"):
        extra["extra_body"] = {"reasoning": {"enabled": False}}  # same no-thinking setting for all judges
    create = client.chat.completions.create_with_completion if raw else client.chat.completions.create
    kwargs = dict(
        model=model,
        response_model=response_model,
        max_tokens=16000,  # dense chunks (e.g. АРИЗ text) yield many items
        max_retries=2,
        temperature=0,  # reproducible runs (ignored by models in thinking mode)
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        **extra,
    )
    for _ in range(3):
        try:
            return create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            if "temperature" in msg and "temperature" in kwargs:
                kwargs.pop("temperature")  # newer models (Claude Sonnet 5.5) refuse it; use their default
            elif "reasoning is mandatory" in msg and "extra_body" in kwargs:
                kwargs["extra_body"] = {"reasoning": {"effort": "low"}}  # cannot be off: keep it minimal
            else:
                raise
    return create(**kwargs)


def extract_chunk(client, model: str, article: dict, chunk: str) -> ChunkExtraction:
    return _call(
        client, model, ChunkExtraction, SYSTEM_PROMPT,
        f"Статья: «{article['title']}»\n\nФрагмент:\n{chunk}",
    )


def check_support(client, model: str, chunk: str, items: List[MethodItem]) -> dict:  # noqa: D401
    """Second pass: do the quotes actually back each statement? Returns {index: verdict}."""
    if not items:
        return {}
    listing = "\n\n".join(
        f"[{i}] ({it.stance}) {it.name}: {it.statement}\nЦитаты:\n" + "\n".join(f"— «{q}»" for q in it.quotes)
        for i, it in enumerate(items)
    )
    result = _call(
        client, model, SupportCheck, CHECK_PROMPT,
        f"Фрагмент:\n{chunk}\n\nПункты:\n{listing}",
    )
    return {v.index: v for v in result.verdicts}


FATAL_MARKERS = ("insufficient balance", "insufficient_balance", "authentication", "invalid api key", "quota")


def is_fatal(exc: Exception) -> bool:
    """Errors that will hit every remaining request: stop instead of retrying all of them."""
    return any(m in str(exc).lower() for m in FATAL_MARKERS)


def done_keys(path: Path) -> set:
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as fh:
        return {(r["file"], r["chunk"]) for r in map(json.loads, fh)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-i", "--input", type=Path, default=Path("data/articles.jsonl"))
    parser.add_argument("-o", "--output", type=Path, default=Path("data/rules/items.jsonl"))
    parser.add_argument("--title", action="append", default=[], help="Select articles whose title contains this (repeatable)")
    parser.add_argument("--file", action="append", default=[], help="Select article by its 'file' field (repeatable)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"litellm model id (default: {DEFAULT_MODEL})")
    parser.add_argument("--max-chunks", type=int, default=0, help="Stop after N new chunks (0 = no limit)")
    parser.add_argument("--check-model", default=DEFAULT_CHECK_MODEL, help=f"litellm model id for the support check (default: {DEFAULT_CHECK_MODEL})")
    parser.add_argument("--workers", type=int, default=8, help="Chunks processed in parallel")
    parser.add_argument("--include-others", action="store_true", help="Also process texts by other authors (author=other)")
    parser.add_argument("--dry-run", action="store_true", help="Show the chunk plan without calling the model")
    args = parser.parse_args()

    articles = load_articles(args.input, args.title, args.file, args.include_others)
    if not articles:
        sys.exit("no articles matched --title/--file")

    plan = [(a, i, c) for a in articles for i, c in enumerate(chunks(flatten(a["text"])))]
    for a in articles:
        n = sum(1 for p in plan if p[0] is a)
        print(f"{a['file']:<28} {a['chars']:>7} chars  {n:>3} chunks  {a['title'][:60]}")
    print(f"total: {len(plan)} chunks")
    if args.dry_run:
        return

    import instructor
    import litellm

    client = instructor.from_litellm(litellm.completion)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    skip = done_keys(args.output)
    todo = [p for p in plan if (p[0]["file"], p[1]) not in skip]
    if args.max_chunks:
        todo = todo[: args.max_chunks]
    norms = {a["file"]: normalize(a["text"]) for a in {id(p[0]): p[0] for p in todo}.values()}

    def process(job):
        article, idx, chunk = job
        result = extract_chunk(client, args.model, article, chunk)
        found = [normalize_kind(it) for it in result.items]
        quote_ok = [[quote_in_text(q, norms[article["file"]]) for q in it.quotes] for it in found]
        to_check = [it for it, qs in zip(found, quote_ok) if all(qs)]
        verdicts = check_support(client, args.check_model, chunk, to_check)
        items, k = [], 0
        for it, qs in zip(found, quote_ok):
            support = reason = stance_ok = None
            if all(qs):
                v = verdicts.get(k)
                if v:
                    support, reason, stance_ok = v.verdict, v.reason, v.stance_ok
                k += 1
            items.append({
                **it.model_dump(),
                "verified": all(qs) and support == "supported" and bool(stance_ok),
                "quote_checks": qs, "support": support, "stance_ok": stance_ok,
                "support_reason": reason,
            })
        return {"file": article["file"], "title": article["title"], "author": article.get("author", "self"),
                "chunk": idx, "items": items}

    verified = total = 0
    with args.output.open("a", encoding="utf-8") as out, ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(process, job): job for job in todo}
        for fut in as_completed(futures):
            article, idx, _ = futures[fut]
            try:
                row = fut.result()
            except Exception as exc:  # noqa: BLE001 - not written, so a rerun retries it
                print(f"fail {article['file']}#{idx}: {exc}", file=sys.stderr)
                if is_fatal(exc):
                    for f in futures:
                        f.cancel()
                    print("stopping: provider account problem (balance/auth); rerun to resume", file=sys.stderr)
                    break
                continue
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            n_ok = sum(i["verified"] for i in row["items"])
            verified += n_ok
            total += len(row["items"])
            print(f"{article['file']}#{idx}: {len(row['items'])} items, {n_ok} verified", flush=True)

    if total:
        print(f"items: {total}, verified (quotes found + supported): {verified} ({verified / total:.0%}) -> {args.output}")


if __name__ == "__main__":
    main()
