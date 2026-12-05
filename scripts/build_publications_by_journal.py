#!/usr/bin/env python3
"""Build bilingual journal statistics directly from the structured bibliography."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections import Counter, defaultdict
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


def qlabel(q, lang):
    return f"Q{q}" if q in (1, 2, 3, 4) else ("N. r." if lang == "fr" else "N/A")


def qbadge(q, lang):
    return f'<span class="sjr-quartile sjr-q{q or 0}">{qlabel(q, lang)}</span>'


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
    return snapshot.get("journals", {}).get(journal, {}).get("years", {}).get(str(year), {})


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


def cross_table(groups, snapshot, current, lang, historical):
    qkeys = [1,2,3,4,None]
    totals = Counter()
    rows = []
    for name, _, js in groups:
        counts = Counter(metric(snapshot, j, y if historical else current).get("q") for j, ys in js for y in ys)
        totals.update(counts)
        rows.append(row(esc(name), [str(counts[q]) for q in qkeys]+[str(sum(counts.values()))]))
    rows.append(row("<strong>Total</strong>", [f'<strong>{totals[q]}</strong>' for q in qkeys]+[f'<strong>{sum(totals.values())}</strong>']))
    caption = ("Quartiles à l’année de publication" if historical else f"Quartiles du millésime {current}, appliqués à tous les articles") if lang == "fr" else ("Quartiles in the publication year" if historical else f"{current} quartiles, applied to all articles")
    return table(["Domaine" if lang == "fr" else "Domain", "Q1", "Q2", "Q3", "Q4", qlabel(None,lang), "Total"], rows, caption, "sjr-cross")


def article_list(data, journal, snapshot, lang, current):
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
        hist = metric(snapshot,j,year).get("q")
        out.append((year, title, f'<li><span class="sjr-article-year">{year} · {qbadge(hist,lang)}</span> {label}</li>'))
    out.sort(key=lambda t:(-t[0],t[1].casefold()))
    return "<ul class=\"sjr-articles\">" + "".join(v for _,_,v in out) + "</ul>"


def render(data, records, config, snapshot, lang):
    fr = lang == "fr"
    years_all = [y for _, ys in records for y in ys]
    total = len(years_all)
    if not total:
        raise RuntimeError("The published-article group is empty.")
    years = list(range(min(years_all), max(years_all)+1))
    current = max((int(y) for y in snapshot["sources"]), default=None)
    groups = group_data(records, config, lang)
    current_counts = Counter(metric(snapshot,j,current).get("q") for j,ys in records for y in ys)
    hist_counts = Counter(metric(snapshot,j,y).get("q") for j,ys in records for y in ys)
    summary = f"{total} articles publiés dans {len(records)} revues entre {years[0]} et {years[-1]}." if fr else f"{total} published articles across {len(records)} journals from {years[0]} to {years[-1]}."
    o = [f'<p class="lead journal-summary">{summary}</p>']
    available = total - current_counts[None]
    hist_available = total - hist_counts[None]
    if current:
        o.append(f'<p class="sjr-highlight"><strong>{current_counts[1]} / {total} ({percent(current_counts[1],total,lang)})</strong> '+
                 (f'articles dans des revues Q1 au classement SJR {current}. ' if fr else f'articles in Q1 journals in the {current} SJR ranking. ')+
                 (f'Quartile {current} renseigné pour {available} articles.' if fr else f'{current} quartile available for {available} articles.')+"</p>")
    o.append('<h2>'+("Grands domaines scientifiques" if fr else "Major scientific domains")+'</h2>')
    for name, color, js in groups:
        n = sum(len(ys) for _,ys in js)
        o.append(f'<div class="sjr-domain-bar"><span>{esc(name)}</span><strong>{n} · {percent(n,total,lang)}</strong>'
                 f'<div class="sjr-bar-track"><span style="width:{100*n/total:.4f}%;background:{esc(color)}"></span></div></div>')
    series = [(name, color, [sum(ys.count(y) for _,ys in js) for y in years]) for name,color,js in groups]
    o.append('<h2>'+("Évolution des domaines" if fr else "Evolution by domain")+'</h2>')
    o.append(stacked_chart(years, series, lang, "Articles par an — moyenne mobile centrée sur cinq ans" if fr else "Articles per year — centred five-year moving average", smooth=True))
    annual_rows = [row(str(y), [str(v[i]) for _,_,v in series]+[str(sum(v[i] for _,_,v in series))]) for i,y in enumerate(years)]
    o.append('<details class="data-details"><summary>'+("Données annuelles exactes par domaine" if fr else "Exact annual counts by domain")+'</summary>'+
             table(["Année" if fr else "Year"]+[n for n,_,_ in series]+["Total"],annual_rows,"Articles par année" if fr else "Articles per year")+'</details>')
    o.append('<h2>'+("Quartiles SJR : vue actuelle et historique" if fr else "SJR quartiles: current and historical views")+'</h2>')
    o.append('<p>'+(
        f'Le classement {current} mesure le positionnement des revues au dernier millésime disponible ; le classement historique utilise strictement le millésime de publication de chaque article. '
        f'Le quartile historique est renseigné pour {hist_available} articles sur {total} ({percent(hist_available,total,lang)}).' if fr else
        f'The {current} ranking measures journal standing in the latest available year; the historical ranking uses strictly each article’s publication year. '
        f'Historical quartiles are available for {hist_available} of {total} articles ({percent(hist_available,total,lang)}).')+'</p>')
    o.append(cross_table(groups,snapshot,current,lang,False))
    o.append(cross_table(groups,snapshot,current,lang,True))
    qcolors=["#438268","#d2b34e","#d58b53","#a95d59","#9c9c9c"]
    qs = [(qlabel(q,lang),color,[sum(1 for j,ys in records for yy in ys if yy==y and metric(snapshot,j,yy).get("q")==q) for y in years]) for q,color in zip([1,2,3,4,None],qcolors)]
    o.append(stacked_chart(years,qs,lang,"Quartiles historiques — nombre annuel d’articles (moyenne mobile centrée sur cinq ans)" if fr else "Historical quartiles — annual article counts (centred five-year moving average)",smooth=True))
    qrows = [row(str(y),[str(v[i]) for _,_,v in qs]+[str(sum(v[i] for _,_,v in qs))]) for i,y in enumerate(years)]
    o.append('<details class="data-details"><summary>'+("Données annuelles exactes par quartile" if fr else "Exact annual counts by quartile")+'</summary>'+
             table(["Année" if fr else "Year","Q1","Q2","Q3","Q4",qlabel(None,lang),"Total"],qrows,"Quartiles historiques par année" if fr else "Historical quartiles by year")+'</details>')
    o.append('<h2>'+("Revues par domaine" if fr else "Journals by domain")+'</h2>')
    o.append('<p>'+("Dans chaque domaine : meilleur quartile (Q1 à Q4), puis nombre d’articles décroissant. Le rang est donné dans la catégorie SJR la plus favorable." if fr else "Within each domain: best quartile (Q1 to Q4), then descending article count. Rank is given in the most favourable SJR category.")+'</p>')
    headers = (["Revue","Articles","Part du total","Période",f"Q SJR {current}","Meilleure catégorie SJR","Rang calculé","Q à la publication"] if fr else
               ["Journal","Articles","Share of total","Period",f"SJR Q {current}","Best SJR category","Calculated rank","Q at publication"])
    for name,color,js in groups:
        if not js:
            continue
        def sortkey(rec):
            j,ys=rec
            return (metric(snapshot,j,current).get("q") or 5,-len(ys),j.casefold())
        js=sorted(js,key=sortkey)
        o.append(f'<h3>{esc(name)} <span class="sjr-domain-count">({sum(len(ys) for _,ys in js)} {"articles"})</span></h3>')
        rows=[]
        for j,ys in js:
            m=metric(snapshot,j,current)
            href=sjr_link(m)
            jtitle=f'<a href="{esc(href)}">{esc(j)}</a>' if href else esc(j)
            period=str(min(ys)) if min(ys)==max(ys) else f"{min(ys)}–{max(ys)}"
            historical=Counter(metric(snapshot,j,y).get("q") for y in ys)
            qhist=" · ".join(f"{qlabel(q,lang)}: {historical[q]}" for q in [1,2,3,4,None] if historical[q])
            rows.append(row(jtitle,[str(len(ys)),percent(len(ys),total,lang),period,qbadge(m.get("q"),lang),esc(m.get("category") or "—"),rank_label(m,lang),esc(qhist)]))
        o.append(table(headers,rows,name,"sjr-journal-table"))
        o.append('<details class="data-details"><summary>'+("Articles et quartile à l’année de publication" if fr else "Articles and quartile in the publication year")+'</summary>')
        for j,ys in js:
            o.append(f'<h4>{esc(j)}</h4>'+article_list(data,j,snapshot,lang,current))
        o.append("</details>")
    o.append('<h2>'+("Méthode et sources" if fr else "Method and sources")+'</h2>')
    if fr:
        o.append('<p>Les domaines constituent un regroupement éditorial des revues, non une classification de chaque article ; une revue est affectée à un seul domaine pour éviter les doubles comptes. Le meilleur quartile est le minimum des quartiles SJR rapportés dans les différentes catégories. En cas d’égalité, la catégorie présentant la meilleure position relative est retenue. Le rang calculé repose sur les scores SJR et les sources disposant d’un score et d’un quartile dans la catégorie ; les ex æquo reçoivent leur rang moyen. Le dénominateur peut différer de celui du portail. N. r. = quartile non renseigné (revue non retrouvée, année non disponible ou absence de quartile). Les cinq années de la moyenne mobile sont réduites aux années disponibles aux extrémités. Les quartiles concernent les revues, pas la qualité individuelle des articles.</p>')
        o.append('<p>Corpus : articles effectivement publiés de la bibliographie exhaustive ; prépublications, articles soumis, rapports et communications exclus. Les variantes historiques de titres (notamment Ground Water/Groundwater et Physical Review E) sont harmonisées. Sources : <a href="https://www.scimagojr.com/">SCImago Journal &amp; Country Rank</a> (données Scopus) ; pour les années couvertes par le jeu ouvert : Dorado, Alayon, Cabacas, Concepcion et Sandig (2026), <a href="https://doi.org/10.5281/zenodo.22954453">Close to the cutoff: boundary proximity, score sensitivity and the year-to-year mobility of SCImago journal quartiles, 2010–2025</a>, données 1999–2025, licence <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Sous-ensemble et calculs dérivés pour ce site.</p>')
        o.append('<p class="backlink"><a href="bibliographie.html">← Retour à la bibliographie exhaustive</a></p><p class="backlink"><a href="publications-au-fil-du-temps.html">→ Publications au fil du temps</a></p>')
    else:
        o.append('<p>Domains are an editorial grouping of journals, not a classification of individual articles; each journal belongs to a single domain to avoid double counting. The best quartile is the minimum reported SJR quartile across categories. When quartiles tie, the category with the best relative position is selected. Calculated rank uses SJR scores among sources with a score and quartile in that category; tied scores receive their average rank. The denominator may differ from the portal. N/A = quartile unavailable (journal not matched, year unavailable or quartile not reported). The centred five-year average uses fewer available years at the edges. Quartiles describe journals, not the quality of individual articles.</p>')
        o.append('<p>Corpus: published journal articles from the full bibliography; preprints, submitted papers, reports and conference contributions excluded. Historical title variants (including Ground Water/Groundwater and Physical Review E) are harmonised. Sources: <a href="https://www.scimagojr.com/">SCImago Journal &amp; Country Rank</a> (Scopus data); for years covered by the open dataset: Dorado, Alayon, Cabacas, Concepcion and Sandig (2026), <a href="https://doi.org/10.5281/zenodo.22954453">Close to the cutoff: boundary proximity, score sensitivity and the year-to-year mobility of SCImago journal quartiles, 2010–2025</a>, data 1999–2025, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Subset and derived calculations for this site.</p>')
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
