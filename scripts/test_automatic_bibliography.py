#!/usr/bin/env python3
"""Exercise automatic counters and ranking selection without mutating site data."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from build_static_bibliography import load_data, reference_counts, sync_reference_counts
from refresh_journal_sjr import refresh_targets, ROOT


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
            self.assertEqual(cfg["cv"]["publication_count"], expected["published_articles"] + 1)
            self.assertEqual(cfg["bibliography_reference_counts"]["published_articles"], expected["published_articles"] + 1)
            self.assertFalse(sync_reference_counts(data, path, check=True))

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
