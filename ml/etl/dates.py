#!/usr/bin/env python3
"""Date every article so the methodology graph can order versions of an idea.

Postulate: a later statement of the author supersedes an earlier one. The
author says so himself (С145: «Предыдущие версии Аксиоматики … утрачивают
свою силу»), so every article needs a date — exact where the corpus states it,
estimated otherwise, always with its source.

Sources, strongest first:
  override   — ``etl/dates_overrides.csv`` (manual corrections, committed)
  edition    — edition dates of the term reference listed on ``enc.htm``
  signature  — the date the author puts at the end of every text
               («Май 1999 г.», «15.11.2002 г.», «Киев 2004.10.31»)
  bib        — the author's own bibliography entries elsewhere in the corpus:
               «Королёв В.А. «С88. …», 13.02.2004 г., (…/works/ws8.html)»
  seq        — median year of the nearest dated neighbours in the series
               (С-number for С-works, otherwise incremental file names);
               approximate. Exact dates far from their neighbours are flagged.

Each date is also clamped from below by the latest own work the article cites
(it cannot predate what it cites).

    python etl/dates.py -o data/dates.json --report data/dates.md
"""

from __future__ import annotations

import argparse
import csv
import json
import calendar
import re
from collections import Counter, defaultdict
from pathlib import Path

DATE_RE = re.compile(
    r"(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>(?:19|20)\d\d)"
    r"|(?P<y2>(?:19|20)\d\d)[.\-](?P<m2>\d{1,2})[.\-](?P<d2>\d{1,2})"
    r"|(?P<y3>(?:19|20)\d\d)"
)
URL_RE = re.compile(r"triz\.org\.ua/((?:works|data|enc|guests|pr)/[\w.~-]+)")
OWN_RE = re.compile(r"Корол[её]в\s+В\.\s?А\.")
OVERRIDES = Path(__file__).with_name("dates_overrides.csv")


MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}
MONTH_RE = re.compile(
    r"\b(?:(?P<day>\d{1,2})\s+)?(?P<mon>январ[ья]|феврал[ья]|марта?|апрел[ья]|ма[йя]|июн[ья]|июл[ья]|"
    r"августа?|сентябр[ья]|октябр[ья]|ноябр[ья]|декабр[ья])\s+(?P<year>(?:19|20)\d\d)",
    re.I,
)


def iso(y: int, mo: int | None = None, d: int | None = None) -> str:
    """Most precise valid ISO-ish date: YYYY-MM-DD, YYYY-MM or YYYY."""
    if not mo or not 1 <= mo <= 12:
        return f"{y:04d}"
    if d and 1 <= d <= calendar.monthrange(y, mo)[1]:
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return f"{y:04d}-{mo:02d}"  # e.g. «31.09.2003» keeps year and month


def parse_date(m: re.Match) -> str | None:
    if m.group("y"):
        return iso(int(m.group("y")), int(m.group("m")), int(m.group("d")))
    if m.group("y2"):
        return iso(int(m.group("y2")), int(m.group("m2")), int(m.group("d2")))
    return m.group("y3")


def parse_month_date(m: re.Match) -> str:
    mon = m.group("mon").lower()
    num = next(v for k, v in sorted(MONTHS.items(), key=lambda kv: -len(kv[0])) if mon.startswith(k))
    return iso(int(m.group("year")), num, int(m.group("day")) if m.group("day") else None)


def sort_key(date: str) -> str:
    """Pad partial dates to mid-period so they sort sensibly against full dates."""
    if len(date) == 4:
        return f"{date}-07-01"
    if len(date) == 7:
        return f"{date}-15"
    return date


def edition_dates(site: Path) -> dict:
    page = re.sub(r"\s+", " ", (site / "enc.htm").read_bytes().decode("cp1251", "replace"))
    out = {}
    for m in re.finditer(r"(\d{4}-\d\d-\d\d)(.{0,300}?)href=\"enc/(ee\d+)\.html\"", page):
        out.setdefault(f"enc/{m.group(3)}.html", m.group(1))
    return out


def bib_dates(articles: list) -> tuple[dict, dict]:
    """Dates the author gives his own works; and the latest own work each article cites."""
    votes, cites = defaultdict(Counter), {}
    for art in articles:
        text = re.sub(r"\s+", " ", art["text"])
        latest = None
        for m in URL_RE.finditer(text):
            seg = text[max(0, m.start() - 250) : m.start()]
            own = list(OWN_RE.finditer(seg))
            if not own:
                continue
            seg = seg[own[-1].start() :]  # only the author's own entry
            dates = [parse_date(d) for d in DATE_RE.finditer(seg)]
            dates = [d for d in dates if d]
            if not dates:
                continue
            date = max(dates, key=len)  # prefer the most precise date in the entry
            target = m.group(1)
            if target != art["file"]:
                votes[target][date] += 1
                latest = max(latest or date, date, key=sort_key)
        if latest:
            cites[art["file"]] = latest
    best = {}
    for f, c in votes.items():
        top = max(c.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        best[f] = top
    return best, cites


AUTHOR_RE = re.compile(r"Корол[её]в")
TAIL_LINES = 3


def _line_date(line: str):
    """(date, is_full) if the line is essentially a date, else None."""
    if len(line) > 60 or re.search(r"[«»\"“”]|http|стр\.|\bс\.|№", line):
        return None
    m = MONTH_RE.search(line)
    date = parse_month_date(m) if m else None
    if not date:
        m = DATE_RE.search(line)
        date = parse_date(m) if m else None
    if not date:
        return None
    rest = line[: m.start()] + line[m.end() :]
    rest = AUTHOR_RE.sub("", MONTH_RE.sub("", rest))
    rest = re.sub(r"(?:19|20)\d\d|\d+|г\.|года?|В\.\s?А\.|[.,()\-–\s]", "", rest)
    return (date, len(date) > 4) if len(rest) <= 25 else None


def signature_date(text: str) -> str | None:
    """The date the author puts at the end of a text («Май 1999 г.», «15.11.2002 г.»,
    «Киев 2004.10.31»). Footnotes or references may follow it, so a candidate
    line is accepted only if it is next to the author's name, or is a dated
    (not year-only) line among the very last lines."""
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    for i in range(len(lines) - 1, -1, -1):
        hit = _line_date(lines[i])
        if not hit:
            continue
        date, full = hit
        near = " ".join(lines[max(0, i - 1) : i + 2])
        if AUTHOR_RE.search(near) or (full and i >= len(lines) - TAIL_LINES):
            return date
    return None


SERIES_ORDER = {"data/w": 0, "works/ws": 1, "works/wx": 2}
WINDOW = 3          # dated neighbours on each side used for a local median
OUTLIER_YEARS = 3   # an exact date this far from its neighbours is flagged


def series_key(art: dict):
    """Position in the author's writing/publication order.

    С-numbered works follow the С-series (writing order). The term reference
    (enc/ee1…ee16) is its own series. Everything else follows file names,
    which are incremental and continue across folders:
    data/w1…w115 → works/ws1…ws99 → works/wx01…wx22.
    """
    m = re.match(r"\s*[СC](\d+)[.\s(]", art["title"])
    if m:
        return ("С", int(m.group(1)))
    m = re.match(r"enc/ee(\d+)", art["file"])
    if m:
        return ("ee", int(m.group(1)))
    m = re.match(r"(data/w|works/ws|works/wx)(\d+)", art["file"])
    if m:
        return ("file", SERIES_ORDER[m.group(1)] * 1000 + int(m.group(2)))
    return None


def as_year(date: str) -> float:
    parts = [int(x) for x in sort_key(date).split("-")]
    return parts[0] + (parts[1] - 1) / 12 + (parts[2] - 1) / 365


def _median(xs: list) -> float:
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def interpolate(articles: list, exact: dict, trusted: set = frozenset()) -> tuple[dict, dict, set]:
    """Robust dating along each series.

    - An exact date well before the items preceding it, or well after the
      items following it, is flagged (an old work posted later, or a misparsed
      date) and not used as anchor. Trusted sources are never flagged.
    - An undated item gets the median year of the nearest valid anchors.
    Returns (estimated dates, order keys, flagged files).
    """
    series = defaultdict(list)
    for art in articles:
        key = series_key(art)
        if key:
            series[key[0]].append((key[1], art["file"]))
    out, order, flagged = {}, {}, set()
    for name, items in series.items():
        items.sort()
        for n, f in items:
            order[f] = f"{name}:{n:05d}"
        anchors = [(n, f, as_year(exact[f])) for n, f in items if f in exact]
        for i, (n, f, y) in enumerate(anchors):
            if f in trusted:
                continue
            before = [a[2] for a in anchors[max(0, i - WINDOW) : i]]
            after = [a[2] for a in anchors[i + 1 : i + 1 + WINDOW]]
            too_early = len(before) >= 2 and y < _median(before) - OUTLIER_YEARS
            too_late = len(after) >= 2 and y > _median(after) + OUTLIER_YEARS
            if too_early or too_late:
                flagged.add(f)
        valid = [(n, y) for n, f, y in anchors if f not in flagged]
        if not valid:
            continue
        for n, f in items:
            if f in exact:
                continue
            before = [y for an, y in valid if an < n][-2:]
            after = [y for an, y in valid if an > n][:2]
            out[f] = str(round(_median(before + after)))
    return out, order, flagged


def load_overrides() -> dict:
    if not OVERRIDES.exists():
        return {}
    with OVERRIDES.open(encoding="utf-8") as fh:
        return {row["file"]: row for row in csv.DictReader(fh) if row.get("file") and row.get("date")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-i", "--input", type=Path, default=Path("data/articles.jsonl"))
    parser.add_argument("--site", type=Path, default=Path("data/site"))
    parser.add_argument("-o", "--output", type=Path, default=Path("data/dates.json"))
    parser.add_argument("--report", type=Path, help="Markdown table for review")
    args = parser.parse_args()

    with args.input.open(encoding="utf-8") as fh:
        articles = [json.loads(line) for line in fh]

    overrides = load_overrides()
    editions = edition_dates(args.site)
    bib, cites = bib_dates(articles)

    result, exact = {}, {}
    for art in articles:
        f = art["file"]
        for source, date in (
            ("override", overrides.get(f, {}).get("date")),
            ("edition", editions.get(f)),
            ("signature", signature_date(art["text"])),
            ("bib", bib.get(f)),
        ):
            if date:
                result[f] = {"date": date, "source": source}
                exact[f] = date
                break

    # An article cannot predate the own works it cites (fixes misparsed dates
    # before they are used as anchors for neighbours).
    for f, lower in cites.items():
        rec = result.get(f)
        if rec and rec["source"] != "override" and sort_key(rec["date"]) < sort_key(lower):
            result[f] = {"date": lower, "source": f"{rec['source']}>=cites"}
            exact[f] = lower

    trusted = {f for f, r in result.items() if r["source"] in ("override", "edition")}
    estimated, order, flagged = interpolate(articles, exact, trusted)
    for f, date in estimated.items():
        lower = cites.get(f)
        if lower and sort_key(date) < sort_key(lower):
            result[f] = {"date": lower, "source": "seq>=cites"}
        else:
            result[f] = {"date": date, "source": "seq"}

    for art in articles:
        f = art["file"]
        if f not in result and cites.get(f):
            result[f] = {"date": cites[f], "source": "cites"}
        if f in result:
            result[f]["title"] = art["title"] + (" *(чужой текст — источник)*" if art.get("author") == "other" else "")
            result[f]["order"] = order.get(f)
            result[f]["check"] = f in flagged

    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    sources = Counter(r["source"] for r in result.values())
    print(f"dated {len(result)} of {len(articles)}: {dict(sources)} -> {args.output}")

    if args.report:
        rows = sorted(
            ((r["date"], r["source"] + (" ⚑" if r["check"] else ""), f, r["title"]) for f, r in result.items()),
            key=lambda x: sort_key(x[0]),
        )
        undated = [a for a in articles if a["file"] not in result]
        lines = [
            "# Датировка статей",
            "",
            "Источники: override — ручная поправка; edition — оглавление справочника;",
            "signature — дата в конце текста; bib — собственная библиография автора;",
            "seq — медиана ближайших датированных соседей по серии С или по номеру файла",
            "(приблизительно); cites — не раньше цитируемых работ.",
            "⚑ — дата сильно расходится с соседями: старая работа, выложенная позже,",
            "или ошибка датировки — проверьте.",
            "",
            "Исправить дату: добавьте строку в `ml/etl/dates_overrides.csv`.",
            "",
            "| Дата | Источник | Файл | Название |",
            "|---|---|---|---|",
            *[f"| {d} | {s} | `{f}` | {t[:80]} |" for d, s, f, t in rows],
        ]
        if undated:
            lines += ["", f"## Без даты ({len(undated)})", ""] + [f"- `{a['file']}` {a['title'][:80]}" for a in undated]
        args.report.write_text("\n".join(lines), encoding="utf-8")
        print(f"report -> {args.report}")


if __name__ == "__main__":
    main()
