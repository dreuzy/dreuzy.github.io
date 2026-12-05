#!/usr/bin/env python3
"""Refresh the small site-specific SCImago snapshot; no web calls during site builds.

Official annual CSV exports are preferred. A cited, versioned CC BY 4.0
research dataset supplies 1999–2025 when the portal cannot be reached.
Never substitute a different year or overwrite a usable snapshot on failure.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
import tempfile
import unicodedata
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

from build_publications_by_journal import journal_records, ROOT

CONFIG = ROOT / "data/journal-domains.json"
SNAPSHOT = ROOT / "data/journal-sjr.json"
ZENODO = "https://zenodo.org/records/22954453/files/sjr_category_panel.parquet?download=1"
ZENODO_MD5 = "2d07196095da725fa6443dcec806c477"
OFFICIAL = "https://www.scimagojr.com/journalrank.php?year={year}&out=xls"


def norm(value):
    value = unicodedata.normalize("NFKD", str(value)).casefold()
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value.replace("&", " and ")).strip()


def issns(value):
    return set(re.findall(r"\b\d{4}-?\d{3}[\dXx]\b", str(value)))


def normalized_issns(value):
    return {i.replace("-", "").upper() for i in issns(value)}


def quartile(value):
    m = re.fullmatch(r"Q?([1-4])(?:\.0)?", str(value).strip().upper())
    return int(m.group(1)) if m else None


def number(value):
    try:
        result = float(str(value).replace(",", "."))
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def identifier(value):
    return str(value).split(".")[0] if value is not None else ""


def download(url, timeout=60):
    request = urllib.request.Request(url, headers={"User-Agent": "PublicationBibliography/1.0 (academic personal website)"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def match_names(records, config, previous):
    """Match exact normalized titles, explicit aliases, verified ISSNs or stable IDs.
    Ambiguous candidates stay unresolved rather than selecting a fuzzy match.
    """
    result = {}
    for journal, _ in records:
        known = previous.get("journals", {}).get(journal, {})
        titles = {norm(t) for t in [journal, *config.get("aliases", {}).get(journal, [])]}
        ids = set(config.get("source_ids", {}).get(journal, [])) | set(known.get("source_ids", []))
        iset = set(config.get("issns", {}).get(journal, [])) | set(known.get("issns", []))
        result[journal] = (titles, ids, iset)
    return result


def resolve(index, rows):
    """Return one source identity per journal/year, or a documented ambiguity."""
    candidates = defaultdict(list)
    for row in rows:
        t, sid, iset = norm(row["title"]), row["id"], row["issns"]
        for journal, (titles, ids, verified_issns) in index.items():
            priority = 3 if sid in ids else 2 if verified_issns & iset else 1 if t in titles else 0
            if priority:
                candidates[journal].append((priority, row))
    resolved = {}
    for journal, matches in candidates.items():
        maximum = max(priority for priority, _ in matches)
        chosen = {row["id"]: row for priority, row in matches if priority == maximum}
        if len(chosen) == 1:
            resolved[journal] = next(iter(chosen.values()))
        else:
            print(f"Ambiguous source for {journal}: {sorted(chosen)}", file=sys.stderr)
    return resolved


def best(categories):
    usable = [c for c in categories if c["q"] in (1, 2, 3, 4)]
    if not usable:
        return None
    return min(usable, key=lambda c: (
        c["q"], (c["rank"] - .5) / c["size"] if c.get("rank") and c.get("size") else 2,
        c.get("category") or "",
    ))


def from_csv(raw, year, index):
    text = raw.decode("utf-8-sig", errors="strict")
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    headers = set(reader.fieldnames or [])
    required = {"Title", "Sourceid", "Issn", "Type", "SJR", "Categories", "SJR Best Quartile"}
    if not required <= headers or f"Total Docs. ({year})" not in headers:
        raise RuntimeError(f"Unexpected export schema/year for {year}: {sorted(headers)[:25]}")
    sources = {}
    by_category = defaultdict(dict)
    for row in reader:
        sid = identifier(row["Sourceid"])
        score = number(row["SJR"])
        if not sid or not row["Title"]:
            continue
        categories = []
        for item in row["Categories"].split(";"):
            match = re.fullmatch(r"\s*(.*?)\s*\(Q([1-4])\)\s*", item)
            if not match:
                continue
            category, q = match.group(1), int(match.group(2))
            categories.append({"category": category, "q": q})
            if score is not None:
                by_category[category][sid] = score
        if row["Type"].strip().casefold() == "journal":
            sources[sid] = {"id": sid, "title": row["Title"], "issns": normalized_issns(row["Issn"]),
                            "categories": categories, "reported": quartile(row["SJR Best Quartile"])}
    if len(sources) < 5000 or len(by_category) < 100:
        raise RuntimeError(f"Incomplete SCImago export for {year}: {len(sources)} journals")
    resolved = resolve(index, sources.values())
    result = {}
    for journal, row in resolved.items():
        cs = []
        for c in row["categories"]:
            scores = by_category[c["category"]]
            score = scores.get(row["id"])
            if score is None:
                rank, size = None, None
            else:
                rank = 1 + sum(s > score for s in scores.values()) + (sum(s == score for s in scores.values()) - 1) / 2
                size = len(scores)
            cs.append({**c, "rank": rank, "size": size})
        chosen = best(cs)
        if row["reported"] is not None and (chosen is None or row["reported"] < chosen["q"]):
            chosen = {"q": row["reported"], "category": None, "rank": None, "size": None}
        result[journal] = (row, chosen)
    return result


def column(names, *alternatives, optional=False):
    mapping = {norm(n): n for n in names}
    for a in alternatives:
        if norm(a) in mapping:
            return mapping[norm(a)]
    if optional:
        return None
    raise RuntimeError(f"Missing column {alternatives}; available: {names}")


def from_zenodo(index, years):
    import math
    import pyarrow.parquet as pq
    raw = download(ZENODO, timeout=120)
    if hashlib.md5(raw).hexdigest() != ZENODO_MD5:
        raise RuntimeError("Unexpected checksum for versioned historical dataset")
    columns = ["source_id", "title_raw", "year", "issn_print", "issn_online", "issn_raw",
               "source_type_standardized", "category_standardized", "category_quartile_numeric",
               "sjr_score", "best_quartile_raw"]
    wanted_titles = set().union(*(v[0] for v in index.values()))
    wanted_ids = set().union(*(v[1] for v in index.values()))
    wanted_issns = set().union(*(v[2] for v in index.values()))
    rows_by_year = defaultdict(dict)
    category_scores = defaultdict(dict)
    with tempfile.NamedTemporaryFile(suffix=".parquet") as fp:
        fp.write(raw)
        fp.flush()
        pf = pq.ParquetFile(fp.name)
        for batch in pf.iter_batches(batch_size=65536, columns=columns):
            for r in batch.to_pylist():
                yr = int(r["year"])
                if yr not in years:
                    continue
                sid = identifier(r["source_id"])
                category = r["category_standardized"]
                q = quartile(r["category_quartile_numeric"])
                score = number(r["sjr_score"])
                if q is not None and score is not None and math.isfinite(score):
                    category_scores[(yr, category)][sid] = score
                if r["source_type_standardized"] != "journal":
                    continue
                iset = normalized_issns(" ".join(str(r[c] or "") for c in ("issn_print", "issn_online", "issn_raw")))
                if norm(r["title_raw"]) not in wanted_titles and sid not in wanted_ids and not iset & wanted_issns:
                    continue
                rec = rows_by_year[yr].setdefault(sid, {
                    "id": sid, "title": r["title_raw"], "issns": iset, "categories": [],
                    "reported": quartile(r["best_quartile_raw"]),
                })
                if q is not None:
                    rec["categories"].append({"category": category, "q": q})
    result = {}
    for yr, sources in rows_by_year.items():
        result[yr] = {}
        for j, r in resolve(index, sources.values()).items():
            for c in r["categories"]:
                scores = category_scores[(yr, c["category"])]
                score = scores.get(r["id"])
                c["rank"] = 1 + sum(s > score for s in scores.values()) + (sum(s == score for s in scores.values()) - 1) / 2 if score is not None else None
                c["size"] = len(scores) if score is not None else None
            metric = best(r["categories"])
            if r["reported"] is not None and (metric is None or r["reported"] < metric["q"]):
                metric = {"q": r["reported"], "category": None, "rank": None, "size": None}
            result[yr][j] = (r, metric)
    return result


def install_year(snapshot, year, matches, provenance, records):
    # A missing/ambiguous record is not silently assigned a quartile.
    if len(matches) < len(records) * .5:
        raise RuntimeError(f"Only {len(matches)} of {len(records)} journals matched in {year}; refusing incomplete data")
    snapshot["sources"][str(year)] = provenance
    for name, _ in records:
        entry = snapshot["journals"].setdefault(name, {"source_ids": [], "issns": [], "years": {}})
        entry["years"].pop(str(year), None)
        if name not in matches:
            continue
        rec, metric = matches[name]
        entry["source_ids"] = sorted(set(entry["source_ids"]) | {rec["id"]})
        entry["issns"] = sorted(set(entry["issns"]) | rec["issns"])
        entry["years"][str(year)] = {"source_id": rec["id"], "source_title": rec["title"], **(metric or {"q": None, "category": None, "rank": None, "size": None})}


def refresh_targets(records, snapshot, latest_candidate, *, missing_only=False, all_years=False):
    """Retry missing eligible journal/year pairs, not years that do not yet exist."""
    pairs = {(j, y) for j, ys in records for y in ys if 1999 <= y <= latest_candidate}
    unresolved = {y for j, y in pairs
                  if snapshot.get("journals", {}).get(j, {}).get("years", {}).get(str(y), {}).get("q") not in (1, 2, 3, 4)}
    # Retry unresolved known years on scheduled refreshes too. The full panel is
    # never downloaded during a routine, offline site build.
    requested = {y for _, y in pairs}
    if missing_only:
        return sorted(unresolved)
    requested.add(latest_candidate)
    if all_years:
        return sorted(requested)
    return sorted(unresolved | {y for y in requested if str(y) not in snapshot["sources"] or y == latest_candidate})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="refresh every publication year")
    parser.add_argument("--missing-only", action="store_true", help="only try to fill missing publication-year rankings")
    parser.add_argument("--csv-dir", type=Path, help="directory with official annual SCImago exports named YEAR.csv")
    args = parser.parse_args()
    records = journal_records(json.loads((ROOT / "data/bibliography.json").read_text(encoding="utf-8")))
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.is_file() else {"schema": 1, "sources": {}, "journals": {}}
    latest_candidate = date.today().year - 1
    targets = refresh_targets(records, snapshot, latest_candidate, missing_only=args.missing_only, all_years=args.all)
    if not targets:
        return 0
    index = match_names(records, config, snapshot)
    missing = []
    # Historical snapshot is a fallback; try the official export first for the newest year.
    for year in sorted(targets, reverse=True):
        if year != latest_candidate and year <= 2025 and not (args.csv_dir and (args.csv_dir / f"{year}.csv").is_file()):
            missing.append(year)
            continue
        try:
            local = args.csv_dir / f"{year}.csv" if args.csv_dir else None
            raw = local.read_bytes() if local and local.is_file() else download(OFFICIAL.format(year=year), timeout=35)
            matches = from_csv(raw, year, index)
            install_year(snapshot, year, matches, {"kind": "scimago", "url": OFFICIAL.format(year=year), "sha256": hashlib.sha256(raw).hexdigest()}, records)
            print(f"SJR {year}: {len(matches)} titles, official CSV")
            index = match_names(records, config, snapshot)
        except Exception as exc:
            print(f"SCImago {year}: {exc}", file=sys.stderr)
            missing.append(year)
    historical = {y for y in missing if y <= 2025}
    # Older years may contain fewer titles because some journals did not exist.
    # Accept a historical year only if it includes most journals actually cited in that year.
    if historical:
        try:
            panels = from_zenodo(index, historical)
            for year in sorted(historical):
                matches = panels.get(year, {})
                required = [(j, ys) for j, ys in records if year in ys]
                if year == latest_candidate:
                    required = records
                if not required or not matches or sum(j in matches for j, _ in required) < len(required) * .5:
                    print(f"Inadequate historical coverage in {year}", file=sys.stderr)
                    continue
                # Preserve all matched titles; do not require not-yet-established journals.
                snapshot["sources"].setdefault(str(year), {"kind": "zenodo", "url": "https://doi.org/10.5281/zenodo.22954453", "version": "1.0.0"})
                for j, _ in records:
                    entry = snapshot["journals"].setdefault(j, {"source_ids": [], "issns": [], "years": {}})
                    if j not in matches:
                        continue
                    rec, metric = matches[j]
                    # Fill a missing result without replacing a verified historical result.
                    if not args.all and entry["years"].get(str(year), {}).get("q") in (1, 2, 3, 4):
                        continue
                    entry["source_ids"] = sorted(set(entry["source_ids"]) | {rec["id"]})
                    entry["issns"] = sorted(set(entry["issns"]) | rec["issns"])
                    entry["years"][str(year)] = {"source_id": rec["id"], "source_title": rec["title"], **(metric or {"q": None, "category": None, "rank": None, "size": None})}
                print(f"SJR {year}: {len(matches)} titles, historical dataset")
        except Exception as exc:
            print(f"Historical dataset unavailable: {exc}", file=sys.stderr)
    # Try official historical exports if the historical dataset did not cover them.
    for year in sorted(historical - {int(y) for y in snapshot["sources"]}, reverse=True):
        try:
            raw = download(OFFICIAL.format(year=year), timeout=20)
            matches = from_csv(raw, year, index)
            required = [(j, ys) for j, ys in records if year in ys]
            if not matches or sum(j in matches for j, _ in required) < len(required) * .5:
                raise RuntimeError("Insufficient relevant titles")
            # The installer uses the cited-year subset to validate but retains all matches.
            install_year(snapshot, year, matches, {"kind": "scimago", "url": OFFICIAL.format(year=year), "sha256": hashlib.sha256(raw).hexdigest()}, [(j, ys) for j, ys in records if j in matches or year in ys])
        except Exception as exc:
            print(f"Historical CSV {year}: {exc}", file=sys.stderr)
            # Avoid repeated blocked requests; a previous snapshot remains intact.
            if "403" in str(exc) or "429" in str(exc):
                break
    if not snapshot["sources"]:
        print("No ranking data available; existing site and snapshot unchanged.", file=sys.stderr)
        return 1
    current = max(int(y) for y in snapshot["sources"])
    if current < latest_candidate:
        print(f"::warning::SJR {latest_candidate} not retrieved; preserving {current}. Supply the official annual CSV with --csv-dir if necessary.")
    print(f"Latest available ranking year: {current}; years cached: {len(snapshot['sources'])}")
    for journal, ys in records:
        metric = snapshot["journals"].get(journal, {}).get("years", {}).get(str(current), {})
        print(f"{journal}: {metric.get('q')} {metric.get('category')} {metric.get('rank')}/{metric.get('size')} | {metric.get('source_title')} | {metric.get('source_id')}")
    SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # Failure to obtain a new year is explicit and never destroys the previous snapshot.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
