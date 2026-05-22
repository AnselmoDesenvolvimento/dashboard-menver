import tempfile
import unittest
from pathlib import Path

from sqlalchemy import select

from integrations.omie.webhooks import enqueue_webhook_event, process_pending_webhooks
from omie_storage import create_omie_engine, omie_webhook_events


class OmieWebhooksTests(unittest.TestCase):
    def test_enqueue_and_process_pending_webhook(self):
        calls = []

        def fake_sync(*args, **kwargs):
            calls.append(("sync", args, kwargs))
            return {"imported": 0, "ignored_duplicates": 0}

        def fake_normalize(*args, **kwargs):
            calls.append(("normalize", args, kwargs))
            return {"total_normalized": 0}

        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'webhooks.sqlite3'}"
            event_id = enqueue_webhook_event(
                database_url,
                {"event": "movement.updated", "entity": "movimento", "date": "2026-05-16"},
                business_slug="brd",
            )
            result = process_pending_webhooks(
                database_url,
                business_slug="brd",
                lookback_days=15,
                sync_func=fake_sync,
                normalize_func=fake_normalize,
            )

            engine = create_omie_engine(database_url)
            with engine.connect() as conn:
                row = conn.execute(
                    select(omie_webhook_events).where(omie_webhook_events.c.event_id == event_id)
                ).mappings().one()
            engine.dispose()

            self.assertEqual(result, {"pending_read": 1, "processed": 1, "errors": 0})
            self.assertEqual(row["status"], "processed")
            self.assertEqual(calls[0][0], "sync")
            self.assertEqual(calls[0][1][3], "alteracao")
            self.assertEqual(calls[0][2]["business_slug"], "brd")
            self.assertEqual(calls[1][0], "normalize")


if __name__ == "__main__":
    unittest.main()
