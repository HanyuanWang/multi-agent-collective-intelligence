"""Isolated real-PostgreSQL retry, crash and immutable-evidence tests."""
import os
from pathlib import Path
import sys
import hashlib
import tempfile
import unittest
from unittest.mock import patch

STAGE = Path(__file__).resolve().parents[1]
PROJECT = Path(os.environ.get("RT_PROJECT_ROOT", str(STAGE)))
sys.path[:0] = [str(PROJECT / ".vendor"), str(PROJECT.parent / ".local-deps"), str(PROJECT), str(PROJECT / "tests")]
import rt_agent
rt_agent.__path__.insert(0, str(STAGE / "rt_agent"))
from rt_agent import store, preanalysis as p
from test_store import IsolatedPostgresTest, synthetic_document, synthetic_extraction
from psycopg.types.json import Jsonb
import psycopg


class PreliminaryPostgresTest(IsolatedPostgresTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with store.connection() as conn:
            for name in ("030_preanalysis.sql", "031_preanalysis_dispatch_index.sql", "032_preanalysis_material_supplements.sql", "034_preanalysis_parallel_dispatch.sql", "035_preanalysis_read_summaries.sql"):
                if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=%s", (name,)).fetchone():
                    conn.execute((STAGE / "migrations" / name).read_text("utf-8"))
                    conn.execute("INSERT INTO schema_migrations(version) VALUES(%s)", (name,))

    def candidate(self, missing=False):
        cid, vid = store.identifier(), store.identifier()
        metadata = {"synthetic": True, "abstract": None if missing else "SYNTHETIC: Reliable evidence is a research challenge. We propose a source-pinned extraction method. Our method achieves 92.3% accuracy with five samples on the synthetic benchmark, compared with 81.2% for baseline A."}
        with store.connection() as conn:
            conn.execute("INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,current_metadata_version) VALUES(%s,%s,'paper','https://example.org/synthetic','SYNTHETIC preliminary test',%s,%s)", (cid, "synthetic:"+cid, Jsonb(metadata), vid))
            conn.execute("INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url) VALUES(%s,%s,'synthetic-v1',%s,%s,'https://example.org/synthetic')", (vid, cid, p.digest(metadata), Jsonb(metadata)))
        return cid

    def batch(self, cid, tag=None, pending=False):
        return p.create_batch([{"candidate_id": cid, "eligibility": {"status": "qualification_pending" if pending else "confirmed", "lane": "author_reported_journal" if pending else "ai_conference", "synthetic": True}}], {"synthetic": True}, {"tag": tag or cid})

    def test_idempotent_batches_and_records_across_batches(self):
        cid = self.candidate()
        first = self.batch(cid)
        second = self.batch(cid)
        self.assertEqual(first["batch"]["id"], second["batch"]["id"])
        done = p.run(first["batch"]["id"])
        self.assertEqual(done["confirmed_completed"], 1)
        other = self.batch(cid, "other:"+cid)
        p.run(other["batch"]["id"])
        self.assertEqual(len(p.detail(cid)), 1)
        record = p.detail(cid)[0]
        self.assertFalse(record["analysis"]["deep_analysis_complete"])
        self.assertEqual(record["analysis"]["external_model_calls"], 0)
        self.assertEqual(len(p.list_records(first["batch"]["id"], q="preliminary", lane="ai_conference", qualification="confirmed")), 1)
        self.assertEqual(p.list_records(first["batch"]["id"], q="' OR 1=1 --"), [])
        self.assertEqual(p.list_records(first["batch"]["id"], qualification="qualification_pending"), [])

    def test_crash_recovery_retains_claim_events(self):
        cid = self.candidate()
        batch = self.batch(cid)["batch"]["id"]
        p.claim(batch, "synthetic-crashed-owner")
        self.assertEqual(p.status(batch)["states"], {"running": 1})
        self.assertEqual(p.run(batch)["records"], 1)
        events = store.rows("SELECT event_type FROM preanalysis_events WHERE batch_id=%s ORDER BY id", (batch,))
        self.assertIn("lease_recovered", [e["event_type"] for e in events])
        self.assertEqual(sum(e["event_type"] == "claimed" for e in events), 2)

    def test_missing_source_is_terminal_gap_and_retry_keeps_failures(self):
        cid = self.candidate(missing=True)
        batch = self.batch(cid)["batch"]["id"]
        outcome = p.run(batch)
        self.assertEqual(outcome["status"], "completed_with_gaps")
        self.assertEqual(outcome["states"], {"source_missing": 1})
        self.assertEqual(p.detail(cid), [])
        self.assertEqual(p.retry(batch, include_missing=True)["requeued"], 1)
        p.run(batch)
        failures = store.one("SELECT count(*) n FROM preanalysis_events WHERE batch_id=%s AND event_type='source_missing'", (batch,))
        self.assertEqual(failures["n"], 2)

    def test_pending_does_not_increase_confirmed_success(self):
        cid = self.candidate()
        batch = self.batch(cid, pending=True)["batch"]["id"]
        result = p.run(batch)
        self.assertEqual(result["confirmed_completed"], 0)
        self.assertEqual(result["qualification_pending_completed"], 1)

    def test_record_manifest_and_event_mutation_rejected(self):
        cid = self.candidate()
        batch = self.batch(cid)["batch"]["id"]
        p.run(batch)
        for query, args in [
            ("UPDATE preanalysis_records SET analysis='{}' WHERE candidate_id=%s", (cid,)),
            ("DELETE FROM preanalysis_events WHERE batch_id=%s", (batch,)),
            ("UPDATE preanalysis_batches SET scope='{}' WHERE id=%s", (batch,)),
            ("DELETE FROM preanalysis_batch_items WHERE batch_id=%s", (batch,)),
        ]:
            with self.assertRaises(psycopg.Error):
                with store.connection() as conn:
                    conn.execute(query, args)

    def test_existing_deep_artifact_stays_unchanged(self):
        doc = synthetic_document()
        extracted = synthetic_extraction(doc)
        extracted["coverage"] = {"deep_analysis_complete": True}
        saved = store.ingest(doc, extracted, self.new_job()["id"])
        before = store.artifact(saved["artifact_id"])
        cid = self.candidate()
        p.run(self.batch(cid)["batch"]["id"])
        self.assertEqual(store.artifact(saved["artifact_id"]), before)

    def test_append_only_supplement_repairs_missing_without_editing_metadata(self):
        cid = self.candidate(missing=True)
        batch = self.batch(cid)["batch"]["id"]
        p.run(batch)
        missing = p.source_missing_items(batch)
        self.assertEqual(len(missing), 1)
        vid = missing[0]["metadata_version_id"]
        before = store.one("SELECT * FROM candidate_versions WHERE id=%s", (vid,))
        abstract = "Reliable extraction remains a challenge. We propose a source-pinned verification method. Our method achieves 85.2% accuracy on the synthetic benchmark using five samples."
        from rt_agent import acquisition
        with tempfile.TemporaryDirectory() as folder, patch.object(acquisition, "allowed_raw_path", return_value=True):
            raw = Path(folder) / "synthetic-source.html"
            raw.write_text("<html><p>"+abstract+"</p></html>", encoding="utf-8")
            receipt = p.add_material_supplement(cid, vid, abstract, "https://example.org/synthetic", "synthetic-publisher-v1", {"type": "official_paper_description", "selector": "p"}, str(raw), hashlib.sha256(raw.read_bytes()).hexdigest())
            p.retry(batch, include_missing=True)
            self.assertEqual(p.run(batch)["states"], {"completed": 1})
            self.assertEqual(p.detail(cid, batch_id=batch)[0]["source_snapshot"]["source_mode"], "official_paper_description")
            self.assertEqual(p.detail(cid, batch_id=batch)[0]["analysis"]["analysis_level"], "rule_extractive_official_description")
        self.assertEqual(store.one("SELECT * FROM candidate_versions WHERE id=%s", (vid,)), before)
        self.assertEqual(p.detail(cid)[0]["source_snapshot"]["material_supplement_id"], receipt["id"])
        self.assertEqual(store.one("SELECT count(*) n FROM preanalysis_events WHERE batch_id=%s AND event_type='source_missing'", (batch,))["n"], 1)
        with self.assertRaises(psycopg.Error):
            with store.connection() as conn:
                conn.execute("UPDATE preanalysis_material_supplements SET abstract='invented' WHERE id=%s", (receipt["id"],))

    def test_parallel_grouped_checkpoints_finish_without_duplicate_or_missing_records(self):
        candidates = [self.candidate() for _ in range(60)]
        batch = p.create_batch([{"candidate_id": cid, "eligibility": {"status": "confirmed", "lane": "ai_conference", "synthetic": True}} for cid in candidates], {"synthetic": True}, {"tag": store.identifier()})["batch"]["id"]
        with patch.dict(os.environ, {"RT_PREANALYSIS_CONCURRENCY": "4", "RT_PREANALYSIS_TRANSACTION_ITEMS": "25"}):
            result = p.run(batch)
        self.assertEqual(result["states"], {"completed": 60})
        self.assertEqual(result["confirmed_completed"], 60)
        self.assertEqual(sum(r["n"] for r in result["qualification_counts"]), 60)
        self.assertEqual(sum(r["n"] for r in result["material_counts"]), 60)
        self.assertEqual(store.one("SELECT count(*) n FROM preanalysis_records WHERE candidate_id=ANY(%s)", (candidates,))["n"], 60)
        self.assertEqual(store.one("SELECT count(*) n FROM preanalysis_events WHERE batch_id=%s AND event_type='preliminary_persisted'", (batch,))["n"], 60)

    def test_read_summaries_follow_current_pointer_and_retry_without_stale_completion(self):
        cid = self.candidate()
        batch = self.batch(cid)["batch"]["id"]
        p.run(batch)
        state = store.one("SELECT s.* FROM preanalysis_task_state s JOIN preanalysis_batch_items i ON i.id=s.item_id WHERE i.batch_id=%s", (batch,))
        original_record = p.detail(cid, batch_id=batch)[0]
        self.assertEqual(state["qualification"], "confirmed")
        self.assertEqual(state["analysis_level"], original_record["analysis"]["analysis_level"])
        # Callers cannot accidentally overwrite summaries independently of the
        # immutable item/record to which they belong.
        store.one("UPDATE preanalysis_task_state SET title='WRONG',qualification='WRONG',analysis_level='WRONG' WHERE item_id=%s RETURNING item_id", (state["item_id"],))
        derived = store.one("SELECT * FROM preanalysis_task_state WHERE item_id=%s", (state["item_id"],))
        self.assertEqual(derived["title"], original_record["source_snapshot"]["title"])
        self.assertEqual(derived["qualification"], "confirmed")
        store.one("UPDATE preanalysis_task_state SET state='failed',record_id=NULL WHERE item_id=%s RETURNING item_id", (state["item_id"],))
        cleared = store.one("SELECT * FROM preanalysis_task_state WHERE item_id=%s", (state["item_id"],))
        self.assertIsNone(cleared["analysis_level"])
        self.assertIsNone(cleared["title"])
        self.assertEqual(p.status(batch)["records"], 0)
        self.assertEqual(p.status(batch)["material_counts"], [])
        self.assertEqual(p.list_records(batch), [])
        self.assertEqual(p.detail(cid, batch_id=batch), [])
        p.retry(batch)
        self.assertEqual(p.status(batch)["states"], {"queued": 1})
        self.assertFalse(p.status(batch)["terminal"])
        p.run(batch)
        self.assertEqual(p.detail(cid, batch_id=batch)[0]["id"], original_record["id"])
        self.assertEqual(p.status(batch)["records"], 1)

    def test_new_batch_reused_record_has_its_own_qualification_summary(self):
        cid = self.candidate()
        old = self.batch(cid)["batch"]["id"]
        p.run(old)
        new = self.batch(cid, "new-pending:"+cid, pending=True)["batch"]["id"]
        self.assertEqual(p.status(new)["states"], {"queued": 1})
        self.assertEqual(p.status(new)["records"], 0)
        p.run(new)
        self.assertEqual(p.status(new)["confirmed_completed"], 0)
        self.assertEqual(p.status(new)["qualification_pending_completed"], 1)
        self.assertEqual(p.status(old)["confirmed_completed"], 1)
        self.assertEqual(p.detail(cid, batch_id=old)[0]["id"], p.detail(cid, batch_id=new)[0]["id"])

    def test_cohort_directory_and_explicit_reading_preserve_prior_batch(self):
        cid = self.candidate()
        old = p.create_batch([{"candidate_id":cid,"eligibility":{"status":"confirmed","lane":"journal_if_ge_10"}}],
            {"label":"SYNTHETIC previous cohort","jif_min":10},{"synthetic":store.identifier()})["batch"]["id"]
        p.run(old)
        before = p.detail(cid,batch_id=old)[0]
        new = p.create_batch([{"candidate_id":cid,"eligibility":{"status":"qualification_pending","lane":"author_reported_journal"}}],
            {"label":"SYNTHETIC IF 8–10 cohort","jif_min":8,"jif_max":10,"jif_max_exclusive":True},
            {"synthetic":store.identifier()})["batch"]["id"]
        directory = {row['id']:row for row in p.list_batches()}
        self.assertEqual(directory[old]['records'],1)
        self.assertEqual(directory[new]['pending'],1)
        self.assertEqual(directory[new]['records'],0)
        self.assertNotIn('manifest',directory[old])
        p.run(new)
        self.assertEqual(p.detail(cid,batch_id=old)[0],before)
        self.assertEqual(p.list_records(old)[0]['eligibility']['lane'],'journal_if_ge_10')
        self.assertEqual(p.list_records(new)[0]['eligibility']['lane'],'author_reported_journal')
        self.assertEqual(p.list_records(new,lane='journal_if_ge_10'),[])
        self.assertEqual(p.detail(cid,batch_id=old)[0]['id'],p.detail(cid,batch_id=new)[0]['id'])
        directory = p.list_batches(limit=1)
        self.assertEqual(len(directory),1)
        self.assertEqual(directory[0]['id'],new)
        self.assertEqual(directory[0]['status'],'completed')


if __name__ == "__main__":
    unittest.main(verbosity=2)
