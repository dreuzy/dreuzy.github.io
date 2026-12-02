#!/usr/bin/env python3
"""Render the bilingual committee inventory from its single JSON source."""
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
    for entry in data["entries"]:
        identifier = entry["id"]
        assert re.fullmatch(r"[a-z0-9-]+", identifier) and identifier not in ids, identifier
        ids.add(identifier)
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


def render(data, lang):
    labels = data["labels"][lang]
    groups = {
        kind: sorted(
            (entry for entry in data["entries"] if entry["type"] == kind),
            key=lambda entry: (-entry["year"], entry["id"]),
        )
        for kind in ("hdr", "phd")
    }
    lines = [
        "<!-- BEGIN JURYS -->",
        f'<p class="lead">{escape(labels["lead"])}</p>',
        f'<p>{len(groups["hdr"])} {escape(labels["hdr_count"])} · {len(groups["phd"])} {escape(labels["phd_count"])}</p>',
        f'<p>{escape(labels["note"])}</p>',
    ]
    for kind, entries in groups.items():
        lines.extend([f'<section class="section-block" id="{kind}">', f"<h2>{escape(labels[kind])}</h2>"])
        for entry in entries:
            link = ""
            if entry["url"]:
                link = (
                    f' · <a href="{escape(entry["url"])}" rel="noopener" target="_blank">'
                    f'{escape(labels["sources"][entry["source_kind"]])}</a>'
                )
            lines.append(
                f'<div class="people-entry" id="jury-{entry["id"]}">'
                f'<div class="name">{entry["year"]} — {escape(entry["name"])}</div>'
                f'<div class="topic"><em>{escape(entry["title"])}</em></div>'
                f'<div class="position">{escape(entry["institution"])} — '
                f'{escape(labels["roles"][entry["role"]])}{link}</div></div>'
            )
        lines.append("</section>")
    lines.extend([f'<p class="backlink"><a href="cv.html">{escape(labels["back"])}</a></p>', "<!-- END JURYS -->"])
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
