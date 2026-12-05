#!/usr/bin/env python3
"""Exercise automatic counters and ranking selection without mutating site data."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from build_static_bibliography import load_data, reference_counts, sync_reference_counts
from refresh_journal_sjr import refresh_targets, ROOT
from build_publications_by_journal import ranked_conferences, metric, counts, provisional_counts


class AutomaticBibliographyTests(unittest.TestCase):
    def test_new_publication_increments_counter(self):
        data = load_data()
        expected = reference_counts(data)
        section = next(s for s in data["sections"] if s["id"] == "articles-dans-des-revues-a-comite-de-lecture")
        group = next(g for g in section["groups"] if g["id"] == "articles-publies")
        group["entries"].append(copy.deepcopy(group["entries"][0]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "site-config.json"
            original = (ROOT / "site-config.json").read_text(encoding="utf-8")
            path.write_text(original, encoding="utf-8")
            self.assertTrue(sync_reference_counts(data, path, check=True))
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertTrue(sync_reference_counts(data, path))
            cfg = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["cv"]["publication_count"], expected["published_articles"] + 1 + len(ranked_conferences(data)))
            self.assertEqual(cfg["cv"]["journal_article_count"], expected["published_articles"] + 1)
            self.assertEqual(cfg["cv"]["ranked_conference_count"], len(ranked_conferences(data)))
            self.assertEqual(cfg["bibliography_reference_counts"]["published_articles"], expected["published_articles"] + 1)
            self.assertFalse(sync_reference_counts(data, path, check=True))

    def test_ranked_conferences_are_published_and_documented(self):
        data = load_data()
        selected = ranked_conferences(data)
        self.assertTrue({"ICCS", "Euro-Par"}.issubset({info["conference"] for _, info in selected}))
        self.assertTrue(all(info["rank"] in ("A", "A*") for _, info in selected))
        sec = next(s for s in data["sections"] if s["id"] == "proceedings-references-dans-web-of-knowledge")
        group = next(g for g in sec["groups"] if g["id"] == "entries")
        entry = next(e for e in group["entries"] if e.get("conference_ranking", {}).get("conference") == "Euro-Par")
        entry["conference_ranking"]["historical_exception"] = False
        with self.assertRaises(RuntimeError):
            ranked_conferences(data)

    def test_provisional_rankings_replaced_by_exact_year(self):
        snapshot = {"sources": {"2024": {}, "2025": {}}, "journals": {
            "Known": {"years": {"2025": {"q": 1}}},
            "Other": {"years": {"2025": {"q": 2}}},
        }}
        records = [("Known", [2024, 2025, 2026]), ("Other", [2026])]
        self.assertEqual(metric(snapshot, "Known", 2024), {})
        self.assertEqual(metric(snapshot, "Known", 2026), {"q": 1, "ranking_year": 2025})
        self.assertEqual(counts(records, snapshot), (4, 2, 1))
        self.assertEqual(provisional_counts(records, snapshot), {(2026, 2025): 2})
        snapshot["sources"]["2026"] = {}
        snapshot["journals"]["Known"]["years"]["2026"] = {"q": 2}
        self.assertEqual(metric(snapshot, "Known", 2026), {"q": 2, "ranking_year": 2026})
        self.assertEqual(metric(snapshot, "Other", 2026), {})
        self.assertEqual(counts(records, snapshot), (4, 1, 2))
        self.assertEqual(provisional_counts(records, snapshot), {})

    def test_regional_studies_proxy_only_for_missing_quartile(self):
        regional = "Journal of Hydrology: Regional Studies"
        parent = "Journal of Hydrology"
        snapshot = {"sources": {"2024": {}, "2025": {}}, "journals": {
            regional: {"years": {"2024": {"q": None, "source_id": "regional"},
                                  "2025": {"q": 2, "rank": 9}}},
            parent: {"years": {"2024": {"q": 1, "rank": 1, "category": "Hydrology", "source_id": "parent"},
                                "2025": {"q": 1}}},
        }}
        fallback = metric(snapshot, regional, 2024)
        self.assertEqual(fallback["q"], 1)
        self.assertEqual(fallback["fallback_journal"], parent)
        self.assertEqual(fallback["source_id"], "regional")
        self.assertNotIn("rank", fallback)
        self.assertNotIn("category", fallback)
        self.assertEqual(metric(snapshot, regional, 2026)["q"], 2)
        self.assertEqual(metric(snapshot, regional, 2025)["rank"], 9)
        self.assertEqual(metric(snapshot, "Unrelated journal", 2024), {})
        snapshot["journals"][regional]["years"]["2024"]["q"] = 3
        self.assertEqual(metric(snapshot, regional, 2024)["q"], 3)

    def test_missing_pair_in_cached_year_and_unreleased_year(self):
        records = [("Known", [2024, 2025, 2026]), ("New", [2024])]
        snapshot = {"sources": {"2024": {}, "2025": {}}, "journals": {
            "Known": {"years": {"2024": {"q": 1}, "2025": {"q": 2}}},
            "New": {"years": {}},
        }}
        self.assertEqual(refresh_targets(records, snapshot, 2025, missing_only=True), [2024])
        self.assertEqual(refresh_targets(records, snapshot, 2025, all_years=True), [2024, 2025])


if __name__ == "__main__":
    unittest.main()
