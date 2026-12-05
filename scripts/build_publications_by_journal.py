#!/usr/bin/env python3
"""Build bilingual journal statistics directly from the structured bibliography."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections import defaultdict
from math import ceil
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


def esc(value):
    return html.escape(str(value), quote=True)


def entries(data):
    section = next(s for s in data["sections"] if s["id"] == "articles-dans-des-revues-a-comite-de-lecture")
    group = next(g for g in section["groups"] if g["id"] == "articles-publies")
    return group["entries"]


def is_q1(snapshot, journal, year):
    return metric(snapshot, journal, year).get("q") == 1


def counts(js, snapshot):
    quartiles = [metric(snapshot, j, y).get("q") for j, ys in js for y in ys]
    return len(quartiles), quartiles.count(1), sum(q not in (1, 2, 3, 4) for q in quartiles)


def percent(n, total, lang):
    val = f"{100 * n / total:.1f}" if total else "0.0"
    return val.replace(".", ",") + " %" if lang == "fr" else val + "%"


def table(headers, rows, caption, cls=""):
    head = "".join(f'<th scope="col">{esc(h)}</th>' for h in headers)
    return (f'<div class="comparison-table {cls}" role="region" aria-label="{esc(caption)}" tabindex="0">'
            f'<table><caption>{esc(caption)}</caption><thead><tr>{head}</tr></thead><tbody>\n'
            + "\n".join(rows) + "\n</tbody></table></div>")


def row(title, cells):
    return f'<tr><th scope="row">{title}</th>' + "".join(f'<td>{x}</td>' for x in cells) + "</tr>"


def metric(snapshot, journal, year):
    """Use the publication year, or provisionally the newest released SJR year.

    Never fill a gap within the released historical period with a different
    year's ranking. The actual year is retained for labelling the result.
    """
    sources = snapshot.get("sources", {})
    latest = max((int(y) for y in sources), default=year)
    ranking_year = min(year, latest)
    record = snapshot.get("journals", {}).get(journal, {}).get("years", {}).get(str(ranking_year), {})
    return {**record, "ranking_year": ranking_year} if record else {}


def provisional_counts(records, snapshot):
    counts_by_year = defaultdict(int)
    for journal, years in records:
        for year in years:
            m = metric(snapshot, journal, year)
            if m.get("q") in (1, 2, 3, 4) and m["ranking_year"] != year:
                counts_by_year[(year, m["ranking_year"])] += 1
    return dict(sorted(counts_by_year.items()))


def rank_label(m, lang):
    rank, size = m.get("rank"), m.get("size")
    if rank is None or size is None:
        return "—"
    val = f"{rank:g}"
    if lang == "fr":
        val = val.replace(".", ",")
    return f"{val} / {size}"


def sjr_link(m):
    sid = str(m.get("source_id", ""))
    return f"https://www.scimagojr.com/journalsearch.php?q={sid}&tip=sid" if sid.isdigit() else ""


def group_data(records, config, lang):
    groups = []
    used = set()
    for domain in config["domains"]:
        overlap = used.intersection(domain["journals"])
        if overlap:
            raise RuntimeError(f"Journals assigned to multiple domains: {overlap}")
        used.update(domain["journals"])
        js = [(j, ys) for j, ys in records if j in domain["journals"]]
        groups.append((domain[lang], domain["color"], js))
    rest = [(j, ys) for j, ys in records if j not in used]
    if rest:
        groups.append(("À classer" if lang == "fr" else "To be classified", "#999999", rest))
        print("Unclassified journals:", ", ".join(j for j, _ in rest), file=sys.stderr)
    return groups


def stacked_chart(years, series, lang, label, smooth=False):
    """Accessible SVG with explicit annual table below; no external JS or plots."""
    w, h = 900, 320
    left, top, right, bottom = 54, 18, 20, 42
    pw, ph = w-left-right, h-top-bottom
    def moving(values):
        return [sum(values[max(0, i-2):i+3]) / len(values[max(0, i-2):i+3]) for i in range(len(values))]
    values = [moving(v) if smooth else v for _, _, v in series]
    upper = [sum(v[i] for v in values) for i in range(len(years))]
    ymax = max(1, ceil(max(upper)))
    step = max(1, ceil(ymax/5))
    ymax = ceil(ymax/step)*step
    def x(i):
        return left + pw*i/max(1, len(years)-1)
    def y(v):
        return top + ph*(1-v/ymax)
    parts = [f'<svg class="sjr-chart" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(label)}">',
             f'<title>{esc(label)}</title>']
    for tick in range(0, ymax+1, step):
        yy = y(tick)
        parts.append(f'<path d="M {left} {yy:.2f} H {w-right}" stroke="currentColor" opacity=".14" fill="none"/>')
        parts.append(f'<text x="{left-10}" y="{yy+4:.2f}" text-anchor="end" fill="currentColor" font-size="12">{tick}</text>')
    cum = [0.0]*len(years)
    for (_, color, _), vals in zip(series, values):
        nextcum = [a+b for a,b in zip(cum, vals)]
        polygon = " ".join(f"{x(i):.2f},{y(v):.2f}" for i,v in enumerate(nextcum))
        polygon += " " + " ".join(f"{x(i):.2f},{y(cum[i]):.2f}" for i in reversed(range(len(years))))
        parts.append(f'<polygon points="{polygon}" fill="{esc(color)}" fill-opacity=".92"/>')
        cum = nextcum
    for i, year in enumerate(years):
        if i == 0 or i == len(years)-1 or (year % 5 == 0 and i > 1 and i < len(years)-2):
            parts.append(f'<text x="{x(i):.2f}" y="{h-18}" text-anchor="middle" fill="currentColor" font-size="12">{year}</text>')
    parts.append("</svg>")
    legend = "".join(f'<span><i style="background:{esc(color)}" aria-hidden="true"></i>{esc(name)}</span>' for name,color,_ in series)
    return f'<figure class="sjr-figure">{"".join(parts)}<figcaption>{esc(label)}</figcaption><div class="sjr-legend">{legend}</div></figure>'


def article_list(data, journal, snapshot, lang):
    out = []
    for entry in entries(data):
        j, year = article_record(entry, lang)
        if j != journal:
            continue
        citation = BeautifulSoup(entry["html"][lang], "html.parser")
        a = citation.select_one("a.bib-link") or citation.select_one("a")
        title = a.get_text(" ", strip=True) if a else citation.get_text(" ", strip=True)
        url = str(a.get("href", "")) if a else ""
        label = f'<a href="{esc(url)}">{esc(title)}</a>' if url.startswith(("https://", "http://")) else esc(title)
        m = metric(snapshot, j, year)
        q1 = m.get("q") == 1
        badge = ' · <span class="sjr-quartile sjr-q1">Q1</span>' if q1 else ""
        if m.get("q") in (1, 2, 3, 4) and m["ranking_year"] != year:
            note = f'SJR {m["ranking_year"]}, provisoire' if lang == "fr" else f'SJR {m["ranking_year"]}, provisional'
            badge += f' <small>({note})</small>'
        if q1 and m.get("category"):
            category = esc(m["category"])
            rank = rank_label(m, lang)
            details = category + (f" · {esc(rank)}" if rank != "—" else "")
            source = sjr_link(m)
            if source:
                details = f'<a href="{esc(source)}">{details}</a>'
            label += f' <small>({details})</small>'
        out.append((year, title, f'<li><span class="sjr-article-year">{year}{badge}</span> {label}</li>'))
    out.sort(key=lambda t:(-t[0],t[1].casefold()))
    return "<ul class=\"sjr-articles\">" + "".join(v for _,_,v in out) + "</ul>"


def ranked_conferences(data):
    """Select published full conference articles with explicitly documented A/A* ranks.

    An exceptionally near historical ranking can be recorded only with a
    separate contemporary source documenting selectivity; it is never
    represented as a ranking from the publication year.
    """
    section = next(s for s in data["sections"] if s["id"] == "proceedings-references-dans-web-of-knowledge")
    published = next(g for g in section["groups"] if g["id"] == "entries")
    selected = []
    for entry in published["entries"]:
        info = entry.get("conference_ranking")
        if not info or info.get("rank") not in ("A", "A*"):
            continue
        year, ranking_year = info["publication_year"], info["ranking_year"]
        for lang in ("fr", "en"):
            citation = BeautifulSoup(entry["html"][lang], "html.parser")
            m = re.search(r"\((19\d{2}|20\d{2})\)", citation.get_text(" ", strip=True))
            if not m or int(m.group(1)) != year:
                raise RuntimeError(f"Conference publication year mismatch: {entry['id']} ({lang})")
        if not info["ranking_source"].startswith("https://portal.core.edu.au/"):
            raise RuntimeError(f"Missing official CORE/ICORE source: {entry['id']}")
        if ranking_year > year:
            if not (info.get("historical_exception") and ranking_year == year + 1
                    and info.get("edition_source") and 0 < info.get("accepted", 0) <= info.get("submitted", 0)):
                raise RuntimeError(f"Unjustified later conference ranking: {entry['id']}")
        selected.append((entry, info))
    return sorted(selected, key=lambda x: (x[1]["rank"] != "A*", -x[1]["publication_year"], x[1]["conference"]))


def conference_table(selected, lang):
    fr = lang == "fr"
    title = "Informatique — conférences A et A*" if fr else "Computer science — A and A* conferences"
    out = [f'<h2 id="ranked-conferences">{esc(title)}</h2>']
    n = len(selected)
    out.append(f'<p><strong>{n}</strong> ' + ("articles publiés dans des actes de conférences internationales, distincts des articles de revue." if fr else "published papers in international conference proceedings, distinct from journal articles.") + '</p>')
    rows = []
    for entry, info in selected:
        citation = BeautifulSoup(entry["html"][lang], "html.parser")
        a = citation.select_one("a.bib-link") or citation.select_one("a")
        paper = esc(a.get_text(" ", strip=True)) if a else esc(citation.get_text(" ", strip=True))
        if a and str(a.get("href", "")).startswith("https://"):
            paper = f'<a href="{esc(a["href"])}">{paper}</a>'
        venue = f'{esc(info["conference"])} {info["publication_year"]}<br/><small>{esc(info["conference_title"])}</small>'
        rank = f'<strong>{esc(info["rank"])}</strong> · <a href="{esc(info["ranking_source"])}">CORE/ICORE {info["ranking_year"]}</a>'
        if info["ranking_year"] > info["publication_year"]:
            rank += " (" + ("premier classement disponible, postérieur d’un an" if fr else "first available ranking, one year later") + ")"
        note = ""
        if info.get("submitted"):
            n, total = info["accepted"], info["submitted"]
            note = f'{n}/{total} ({percent(n,total,lang)}) ' + ("articles acceptés" if fr else "papers accepted")
        if info.get("edition_source"):
            note = (note + " · " if note else "") + f'<a href="{esc(info["edition_source"])}">' + ("Source de l’édition" if fr else "Edition source") + "</a>"
        rows.append(row(venue,[paper,rank,note or "—"]))
    if rows:
        out.append(table(["Conférence","Article","Classement","Source / sélectivité"] if fr else ["Conference","Paper","Rank","Source / selectivity"], rows, title, "sjr-conference-table"))
    out.append('<p><small>'+("Seuls les articles publiés, documentés A ou A* dans CORE/ICORE au millésime de publication ou dans le dernier millésime antérieur disponible, sont retenus. Exception historique explicite : Euro-Par 2007, classée A en 2008 et dont la sélectivité de 2007 est documentée. Les articles soumis, les autres proceedings et les abstracts ne sont pas inclus. A/A* et Q1 sont des indicateurs distincts." if fr else "Only published papers documented as A or A* in CORE/ICORE in the publication year or the last available earlier ranking are counted. Explicit historical exception: Euro-Par 2007, ranked A in 2008, with documented selectivity in 2007. Submitted papers, other proceedings and abstracts are excluded. A/A* and Q1 are distinct indicators.")+'</small></p>')
    return "\n".join(out)


def render(data, records, config, snapshot, lang):
    fr = lang == "fr"
    years_all = [y for _, ys in records for y in ys]
    total = len(years_all)
    if not total:
        raise RuntimeError("The published-article group is empty.")
    conferences = ranked_conferences(data)
    conference_years = [info["publication_year"] for _, info in conferences]
    combined_total = total + len(conferences)
    years = list(range(min(years_all + conference_years), max(years_all + conference_years)+1))
    groups = group_data(records, config, lang)
    _, q1, missing = counts(records, snapshot)
    summary = (f"{combined_total} articles scientifiques publiés : {total} articles dans {len(records)} revues et {len(conferences)} articles dans des conférences A/A*, entre {years[0]} et {years[-1]}." if fr else f"{combined_total} published research papers: {total} articles in {len(records)} journals and {len(conferences)} papers in A/A* conferences, from {years[0]} to {years[-1]}.")
    o = [f'<p class="lead journal-summary">{summary}</p>']
    known = total - missing
    provisional = provisional_counts(records, snapshot)
    qualified = q1 + len(conferences)
    classified = known + len(conferences)
    if fr:
        o.append(f'<p class="sjr-highlight"><strong>{qualified} / {classified} ({percent(qualified,classified,lang)})</strong> articles classés Q1 en revue ou A/A* en conférence, parmi les articles dont le classement est documenté. '
                 f'Dont {q1} / {known} articles de revue Q1 ({percent(q1,known,lang)}). {missing} articles de revue sans classement disponible sont exclus de ces pourcentages, mais inclus dans le total des articles.</p>')
    else:
        o.append(f'<p class="sjr-highlight"><strong>{qualified} / {classified} ({percent(qualified,classified,lang)})</strong> papers in Q1 journals or A/A* conferences, among papers with a documented ranking. '
                 f'Including {q1} / {known} Q1 journal articles ({percent(q1,known,lang)}). {missing} journal articles without an available ranking are excluded from these percentages but included in the total paper count.</p>')
    if provisional:
        for (publication_year, ranking_year), n in provisional.items():
            text = (f'Pour les {n} articles de {publication_year}, le classement SJR {ranking_year} est utilisé à titre provisoire, en attendant celui de {publication_year}.'
                    if fr else f'For the {n} articles from {publication_year}, the {ranking_year} SJR ranking is used provisionally until the {publication_year} ranking is available.')
            o.append(f'<p class="sjr-provisional">{esc(text)}</p>')
    o.append('<h2>'+("Grands domaines scientifiques" if fr else "Major scientific domains")+'</h2>')
    o.append('<p>'+("Répartition des articles de revue et des articles de conférence A/A* retenus." if fr else "Distribution of journal articles and selected A/A* conference papers.")+'</p>')
    series = [(name, color, [sum(ys.count(y) for _,ys in js) for y in years]) for name,color,js in groups]
    conference_name = "Informatique — conférences A/A*" if fr else "Computer science — A/A* conferences"
    series.append((conference_name, "#596c92", [conference_years.count(y) for y in years]))
    for name, color, values in series:
        n = sum(values)
        o.append(f'<div class="sjr-domain-bar"><span>{esc(name)}</span><strong>{n} · {percent(n,combined_total,lang)}</strong>'
                 f'<div class="sjr-bar-track"><span style="width:{100*n/combined_total:.4f}%;background:{esc(color)}"></span></div></div>')
    o.append('<h2>'+("Évolution des domaines" if fr else "Evolution by domain")+'</h2>')
    o.append(stacked_chart(years, series, lang, "Articles de revue et de conférence A/A* par an — moyenne mobile centrée sur cinq ans" if fr else "Journal articles and A/A* conference papers per year — centred five-year moving average", smooth=True))
    annual_rows = [row(str(y), [str(v[i]) for _,_,v in series]+[str(sum(v[i] for _,_,v in series))]) for i,y in enumerate(years)]
    o.append('<details class="data-details"><summary>'+("Données annuelles exactes par domaine" if fr else "Exact annual counts by domain")+'</summary>'+
             table(["Année" if fr else "Year"]+[n for n,_,_ in series]+["Total"],annual_rows,"Articles par année" if fr else "Articles per year")+'</details>')
    o.append('<h2>'+("Revues par domaine" if fr else "Journals by domain")+'</h2>')
    o.append('<p>'+("Dans chaque domaine, les revues sont classées par nombre décroissant d’articles Q1 (millésime de publication ou dernier millésime disponible à titre provisoire), puis par nombre total d’articles." if fr else "Within each domain, journals are ranked by descending number of Q1 articles (publication-year ranking or latest available ranking provisionally), then by total article count.")+'</p>')
    headers = (["Revue","Articles","Part des articles de revue","Période","Q1","Part Q1 (classés)"] if fr else
               ["Journal","Articles","Share of journal articles","Period","Q1","Q1 share (ranked)"])
    for name,color,js in groups:
        if not js:
            continue
        js=sorted(js,key=lambda rec:(-counts([rec],snapshot)[1],-len(rec[1]),rec[0].casefold()))
        n,domain_q1,domain_missing=counts(js,snapshot)
        o.append(f'<h3>{esc(name)} <span class="sjr-domain-count">({domain_q1} Q1 / {n-domain_missing} {('classés' if fr else 'ranked')})</span></h3>')
        rows=[]
        for j,ys in js:
            n,q,miss=counts([(j,ys)],snapshot)
            period=str(min(ys)) if min(ys)==max(ys) else f"{min(ys)}–{max(ys)}"
            href=next((sjr_link(metric(snapshot,j,y)) for y in sorted(set(ys),reverse=True) if sjr_link(metric(snapshot,j,y))),"")
            jtitle=f'<a href="{esc(href)}">{esc(j)}</a>' if href else esc(j)
            qtext=str(q) if miss<n else "—"
            ratio=percent(q,n-miss,lang) if miss<n else "—"
            rows.append(row(jtitle,[str(n),percent(n,total,lang),period,f'<strong>{qtext}</strong>',ratio]))
        o.append(table(headers,rows,name,"sjr-journal-table"))
        o.append('<details class="data-details"><summary>'+("Articles (mention Q1 et millésime provisoire le cas échéant)" if fr else "Articles (Q1 and provisional ranking year where applicable)")+'</summary>')
        for j,ys in js:
            o.append(f'<h4>{esc(j)}</h4>'+article_list(data,j,snapshot,lang))
        o.append("</details>")
    o.append(conference_table(conferences, lang))
    o.append('<h2>'+("Méthode et sources" if fr else "Method and sources")+'</h2>')
    if fr:
        o.append(f'<p>Les domaines sont attribués aux revues, non aux articles. Le classement Q1 dans au moins une catégorie SJR est évalué à l’année de publication. Pour une année de publication postérieure au dernier millésime SJR disponible, ce dernier est utilisé provisoirement et signalé comme tel ; le classement exact le remplacera dès son intégration aux données. Aucun remplacement n’est effectué pour les lacunes historiques. Parmi les {total} articles de revue, {missing} n’ont pas de classement renseigné ; ils sont inclus dans le total des articles mais exclus du dénominateur des proportions Q1. Un tiret indique une revue dont aucun article ne dispose d’un classement. Les rangs des articles Q1 sont calculés dans la catégorie la plus favorable à partir des scores SJR, avec rang moyen pour les ex æquo ; le dénominateur peut différer de celui du portail. Le quartile qualifie la revue et non la qualité de l’article.</p>')
        o.append('<p>Corpus des revues : articles effectivement publiés de la bibliographie exhaustive ; prépublications, articles soumis, rapports et communications exclus. Le total des domaines inclut aussi les articles de conférence A/A* documentés. Les pourcentages Q1 des revues portent sur les articles de revue classés ; la proportion globale Q1 ou A/A* réunit les deux indicateurs sans les assimiler. Les variantes historiques de titres (notamment Ground Water/Groundwater et Physical Review E) sont harmonisées. Sources : <a href="https://www.scimagojr.com/">SCImago Journal &amp; Country Rank</a> (données Scopus) ; pour les années couvertes par le jeu ouvert : Dorado, Alayon, Cabacas, Concepcion et Sandig (2026), <a href="https://doi.org/10.5281/zenodo.22954453">Close to the cutoff: boundary proximity, score sensitivity and the year-to-year mobility of SCImago journal quartiles, 2010–2025</a>, données 1999–2025, licence <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Sous-ensemble et calculs dérivés pour ce site.</p>')
        o.append('<p class="backlink"><a href="bibliographie.html">← Retour à la bibliographie exhaustive</a></p><p class="backlink"><a href="publications-au-fil-du-temps.html">→ Publications au fil du temps</a></p>')
    else:
        o.append(f'<p>Domains are assigned to journals rather than articles. Q1 in at least one SJR category is evaluated in the publication year. For publication years later than the latest available SJR year, that latest ranking is used provisionally and labelled accordingly; the exact year replaces it as soon as it is imported. Historical gaps are not filled with a different year's ranking. Of the {total} journal articles, {missing} have unavailable rankings; they are included in total article counts but excluded from Q1 percentage denominators. A dash indicates a journal for which no article has a ranking. Ranks of Q1 articles are calculated in the most favourable category from SJR scores, using average positions for ties; denominators may differ from the portal. Quartiles describe journals rather than individual article quality.</p>')
        o.append('<p>Journal corpus: published journal articles from the full bibliography; preprints, submitted papers, reports and conference contributions excluded. The domain total also includes documented A/A* conference papers. Q1 journal shares use ranked journal articles; the combined Q1 or A/A* share reports both indicators without treating them as equivalent. Historical title variants (including Ground Water/Groundwater and Physical Review E) are harmonised. Sources: <a href="https://www.scimagojr.com/">SCImago Journal &amp; Country Rank</a> (Scopus data); for years covered by the open dataset: Dorado, Alayon, Cabacas, Concepcion and Sandig (2026), <a href="https://doi.org/10.5281/zenodo.22954453">Close to the cutoff: boundary proximity, score sensitivity and the year-to-year mobility of SCImago journal quartiles, 2010–2025</a>, data 1999–2025, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Subset and derived calculations for this site.</p>')
        o.append('<p class="backlink"><a href="bibliography.html">← Back to the full bibliography</a></p><p class="backlink"><a href="publications-over-time.html">→ Publications over time</a></p>')
    return "\n".join(o)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    data=json.loads((ROOT/"data/bibliography.json").read_text(encoding="utf-8"))
    config=json.loads((ROOT/"data/journal-domains.json").read_text(encoding="utf-8"))
    snapshot=json.loads((ROOT/"data/journal-sjr.json").read_text(encoding="utf-8"))
    records=journal_records(data)
    if not snapshot["sources"]:
        raise RuntimeError("SJR snapshot is empty; run scripts/refresh_journal_sjr.py.")
    stale=[]
    for lang,path in PAGES.items():
        source=path.read_text(encoding="utf-8")
        generated=render(data,records,config,snapshot,lang)
        start="<!-- BEGIN JOURNAL STATISTICS -->"
        end="<!-- END JOURNAL STATISTICS -->"
        pattern=re.escape(start)+r".*?"+re.escape(end)
        if start not in source:
            pattern=r'(?<=</h1>)\s*<p class="lead journal-summary">.*?(?=</main>)'
            replacement="\n"+start+"\n"+generated+"\n"+end+"\n"
        else:
            replacement=start+"\n"+generated+"\n"+end
        output,n=re.subn(pattern,lambda _:replacement,source,flags=re.DOTALL)
        if n!=1:
            raise RuntimeError(f"Missing or duplicate journal statistics block: {path}")
        if output!=source:
            stale.append(str(path.relative_to(ROOT)))
            if not args.check:
                path.write_text(output,encoding="utf-8")
    print(f"Journal statistics: {sum(len(ys) for _,ys in records)} articles in {len(records)} journals; SJR {max(int(y) for y in snapshot['sources'])}.")
    if args.check and stale:
        print(f"Stale journal statistics: {stale}; run make bibliography.",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
