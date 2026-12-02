#!/usr/bin/env python3
"""Render the bilingual committee and doctoral supervision inventory."""
import argparse
import html
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
PAGES = {"fr": "jurys.html", "en": "en/thesis-and-hdr-committees.html"}
MARKERS = re.compile(r"<!-- BEGIN JURYS -->.*?<!-- END JURYS -->", re.S)
escape = html.escape


def validate(data):
    ids = set()
    for entry in data["entries"] + data["supervision"]:
        identifier = entry["id"]
        assert re.fullmatch(r"[a-z0-9-]+", identifier) and identifier not in ids, identifier
        ids.add(identifier)
        if "status" in entry:
            assert entry["status"] in ("defended", "ongoing", "historical"), identifier
            assert entry["title_kind"] in ("title", "topic"), identifier
        else:
            assert entry["type"] in ("hdr", "phd"), identifier
        assert isinstance(entry["year"], int), identifier
        assert entry["basis"] in ("activity_records", "public"), identifier
        for key in ("name", "institution", "title"):
            assert entry[key].strip(), (identifier, key)
        for lang in PAGES:
            labels = data["labels"][lang]
            assert entry["role"] in labels["roles"], identifier
            if entry["url"]:
                parsed = urlparse(entry["url"])
                assert parsed.scheme == "https" and parsed.netloc, identifier
                assert entry["source_kind"] in labels["sources"], identifier
            else:
                assert entry["source_kind"] == "cv" and entry["basis"] == "activity_records", identifier


def ordered(entries):
    # Stable descending chronological order, then ascending stable identifier.
    return sorted(sorted(entries, key=lambda e: e["id"]),
                  key=lambda e: (e["year"], e.get("date") or ""), reverse=True)


def render(data, lang):
    labels = data["labels"][lang]
    lines = ["<!-- BEGIN JURYS -->"]

    def render_entry(entry, supervision=False):
        year = str(entry["year"])
        if supervision and entry["status"] == "ongoing":
            year += "–"
        if supervision and entry.get("period"):
            year = entry["period"]
        link = ""
        if entry["url"]:
            link = (
                f' · <a href="{escape(entry["url"])}" rel="noopener" target="_blank">'
                f'{escape(labels["sources"][entry["source_kind"]])}</a>'
            )
        prefix = escape(labels["topic"]) if supervision and entry["title_kind"] == "topic" else ""
        collaborators = ""
        if supervision and entry.get("collaborators"):
            collaborators = f'<div class="supervision">{escape(labels["collaborators"])}{escape(entry["collaborators"])}</div>'
        caveat = ""
        if supervision and entry["status"] == "historical":
            caveat = f'<div class="position">{escape(labels["historical_note"])}</div>'
        anchor_prefix = "supervision" if supervision else "jury"
        return (
            f'<div class="people-entry" id="{anchor_prefix}-{entry["id"]}">'
            f'<div class="name">{year} — {escape(entry["name"])}</div>'
            f'<div class="topic">{prefix}<em>{escape(entry["title"])}</em></div>'
            f'<div class="position">{escape(entry["institution"])} — '
            f'{escape(labels["roles"][entry["role"]])}{link}</div>{collaborators}{caveat}</div>'
        )

    for kind in ("hdr", "phd"):
        lines.extend([f'<section class="section-block" id="{kind}">', f"<h2>{escape(labels[kind])}</h2>"])
        for entry in ordered(e for e in data["entries"] if e["type"] == kind):
            lines.append(render_entry(entry))
        lines.append("</section>")
    lines.extend(['<section class="section-block" id="supervision">', f'<h2>{escape(labels["supervision"])}</h2>'])
    for status in ("defended", "ongoing", "historical"):
        entries = ordered(e for e in data["supervision"] if e["status"] == status)
        if not entries:
            continue
        lines.append(f'<h3 id="{status}">{escape(labels[status])}</h3>')
        for entry in entries:
            lines.append(render_entry(entry, True))
    team = "equipe.html" if lang == "fr" else "team.html"
    lines.extend([f'<p class="backlink"><a href="{team}">{escape(labels["team"])}</a></p>',
                  "</section>", f'<p>{escape(labels["note"])}</p>',
                  f'<p class="backlink"><a href="cv.html">{escape(labels["back"])}</a></p>',
                  "<!-- END JURYS -->"])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = json.loads((ROOT / "data/jurys.json").read_text(encoding="utf-8"))
    validate(data)
    failed = False
    for lang, name in PAGES.items():
        path = ROOT / name
        original = path.read_text(encoding="utf-8")
        updated, count = MARKERS.subn(lambda _: render(data, lang), original)
        if count != 1:
            raise ValueError(f"{name}: expected exactly one inventory block, found {count}")
        if updated != original:
            if args.check:
                print(f"{name}: stale committee inventory; run make jurys", file=sys.stderr)
                failed = True
            else:
                path.write_text(updated, encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
