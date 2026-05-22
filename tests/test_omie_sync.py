import unittest
from datetime import date

from integrations.omie.sync import incremental_window, sync_omie_full, sync_omie_incremental


class OmieSyncTests(unittest.TestCase):
    def test_incremental_window_uses_configurable_lookback(self):
        self.assertEqual(
            incremental_window(lookback_days=15, today=date(2026, 5, 21)),
            ("06/05/2026", "21/05/2026"),
        )

    def test_sync_omie_incremental_calls_raw_and_normalizer_idempotently(self):
        calls = []

        def fake_sync(*args, **kwargs):
            calls.append(("sync", args, kwargs))
            return {"imported": 0, "ignored_duplicates": 10}

        def fake_normalize(*args, **kwargs):
            calls.append(("normalize", args, kwargs))
            return {"total_normalized": 10, "total_inserted": 0}

        result = sync_omie_incremental(
            "sqlite:///:memory:",
            business_slug="brd",
            lookback_days=15,
            sync_func=fake_sync,
            normalize_func=fake_normalize,
        )

        self.assertEqual(result["mode"], "incremental")
        self.assertEqual(result["raw"]["ignored_duplicates"], 10)
        self.assertEqual(result["normalization"]["total_inserted"], 0)
        self.assertEqual(calls[0][0], "sync")
        self.assertEqual(calls[0][1][3], "alteracao")
        self.assertEqual(calls[0][2]["business_slug"], "brd")

    def test_sync_omie_full_converts_iso_dates_and_runs_categories_first(self):
        calls = []

        def fake_categories(*args, **kwargs):
            calls.append(("categories", args, kwargs))
            return {"read": 1, "written": 1}

        def fake_sync(*args, **kwargs):
            calls.append(("sync", args, kwargs))
            return {"imported": 1, "ignored_duplicates": 0}

        def fake_normalize(*args, **kwargs):
            calls.append(("normalize", args, kwargs))
            return {"total_normalized": 1, "total_inserted": 1}

        result = sync_omie_full(
            "sqlite:///:memory:",
            business_slug="brd",
            start_date="2026-05-10",
            end_date="2026-05-16",
            categories_func=fake_categories,
            sync_func=fake_sync,
            normalize_func=fake_normalize,
        )

        self.assertEqual(result["start_date"], "10/05/2026")
        self.assertEqual(result["end_date"], "16/05/2026")
        self.assertEqual([call[0] for call in calls], ["categories", "sync", "normalize"])
        self.assertEqual(calls[1][1][1:4], ("10/05/2026", "16/05/2026", "emissao"))


if __name__ == "__main__":
    unittest.main()
