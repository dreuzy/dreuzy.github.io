#!/usr/bin/env python3
"""Build bilingual journal statistics directly from the structured bibliography."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
PAGES = {
    "fr": ROOT / "publications-par-revue.html",
    "en": ROOT / "en" / "publications-by-journal.html",
}
# Keep distinct journal titles separate; combine known historical spellings.
ALIASES = {"ground water": "Groundwater", "groundwater": "Groundwater"}


def article_record(entry: dict, lang: str) -> tuple[str, int]:
    citation = BeautifulSoup(entry["html"][lang], "html.parser")
    journal = citation.select_one(".smallcaps")
    year = re.search(r"\((19\d{2}|20\d{2})\)", citation.get_text(" ", strip=True))
    if journal is None or year is None:
        raise RuntimeError(f"Missing journal or publication year: {entry['id']} ({lang})")
    name = " ".join(journal.get_text(" ", strip=True).split())
    if not name:
        raise RuntimeError(f"Empty journal: {entry['id']}")
    return ALIASES.get(name.casefold(), name), int(year.group(1))


def journal_records(data: dict) -> list[tuple[str, list[int]]]:
    section = next(s for s in data["sections"] if s["id"] == "articles-dans-des-revues-a-comite-de-lecture")
    group = next(g for g in section["groups"] if g["id"] == "articles-publies")
    records: dict[str, list[int]] = defaultdict(list)
    for entry in group["entries"]:
        name, year = article_record(entry, "fr")
        if (name, year) != article_record(entry, "en"):
            raise RuntimeError(f"FR/EN journal or year mismatch: {entry['id']}")
        records[name].append(year)
    return sorted(records.items(), key=lambda item: (-len(item[1]), item[0].casefold()))


def render(records: list[tuple[str, list[int]]], lang: str) -> tuple[str, str]:
    years = [year for _, values in records for year in values]
    total = len(years)
    if not total:
        raise RuntimeError("The published-article group is empty.")
    first, last = min(years), max(years)
    if lang == "fr":
        summary = f"{total} articles publiés dans {len(records)} revues entre {first} et {last}."
    else:
        summary = f"{total} published articles across {len(records)} journals from {first} to {last}."
    maximum = max(len(values) for _, values in records)
    rows = []
    for journal, values in records:
        n = len(values)
        tenth = (n * 1000 + total // 2) // total
        share = f"{tenth // 10},{tenth % 10} %" if lang == "fr" else f"{tenth // 10}.{tenth % 10}%"
        first, last = min(values), max(values)
        period = str(first) if first == last else f"{first}–{last}"
        rows.append(
            f'<tr><th scope="row">{html.escape(journal)}</th>'
            f'<td><span class="journal-count">{n}<meter aria-hidden="true" min="0" max="{maximum}" value="{n}"></meter></span></td>'
            f'<td>{share}</td><td>{period}</td></tr>'
        )
    return summary, "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if generated statistics are stale")
    args = parser.parse_args()
    data = json.loads((ROOT / "data" / "bibliography.json").read_text(encoding="utf-8"))
    records = journal_records(data)
    stale = []
    for lang, path in PAGES.items():
        summary, rows = render(records, lang)
        source = path.read_text(encoding="utf-8")
        output, summaries = re.subn(
            r'(<p class="lead journal-summary">).*?(</p>)',
            lambda m: m.group(1) + summary + m.group(2),
            source, flags=re.DOTALL,
        )
        output, tables = re.subn(
            r"(<tbody>).*?(</tbody>)",
            lambda m: m.group(1) + "\n" + rows + "\n" + m.group(2),
            output, flags=re.DOTALL,
        )
        if summaries != 1 or tables != 1:
            raise RuntimeError(f"Missing or duplicate journal statistics markup: {path}")
        if output != source:
            stale.append(path.relative_to(ROOT))
            if not args.check:
                path.write_text(output, encoding="utf-8")
    print(f"Journal statistics: {sum(len(v) for _, v in records)} articles in {len(records)} journals.")
    if args.check and stale:
        print(f"Stale journal statistics: {stale}; run make bibliography.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
