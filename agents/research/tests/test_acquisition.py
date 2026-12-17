"""Synthetic unit fixtures only; live business acceptance is separate."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".local-deps"), str(ROOT / "research-technology")]
from rt_agent import acquisition as a, extraction as e


class AcquisitionTests(unittest.TestCase):
    def test_official_article_title_ignores_navigation_heading(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup('<h1>Open Menu</h1><main><h1>Actual Research Title</h1></main>', 'html.parser')
        self.assertEqual('Actual Research Title', a._title(soup))

    def test_private_and_mixed_dns_rejected(self):
        for ips in (("127.0.0.1",), ("8.8.8.8", "192.168.1.1"), ("::1",)):
            with patch.object(a.socket, "getaddrinfo", return_value=[(2, 1, 6, "", (ip, 443)) for ip in ips]):
                with self.assertRaises(a.AcquisitionError):
                    a.public_target("https://public.example/research")

    def test_credentials_and_non_http_blocked(self):
        for url in ("file:///tmp/x", "https://user:secret@example.com", "http://example.com:8000", "http://example.com/\nsecret"):
            with self.assertRaises(a.AcquisitionError):
                a.public_target(url)

    def test_arxiv_version_is_not_duplicate_work(self):
        self.assertEqual(a._arxiv_id("https://arxiv.org/abs/2401.12345v3"), "2401.12345v3")
        self.assertIsNone(a._arxiv_id("https://evil.example/abs/2401.12345v3"))
        self.assertIsNone(a._arxiv_id("https://arxiv.org/abs/not-a-paper"))

    def test_sections_keep_late_appendix(self):
        raw = ('<article class="ltx_document"><h1>Synthetic unit fixture</h1>'
               '<h2 id="method">Method</h2><p>' + 'method evidence ' * 20 + '</p>'
               '<h2 id="appendix">Appendix</h2><p>LAST_APPENDIX_EVIDENCE</p></article>').encode()
        parsed = a.parse_html(raw, "https://arxiv.org/html/2401.12345v1", paper=True)
        self.assertIn("LAST_APPENDIX_EVIDENCE", parsed["sections"][-1]["text"])
        self.assertFalse(parsed["coverage"]["truncated"])
        self.assertFalse(parsed["coverage"]["tables_visually_verified"])

    def test_abstract_page_is_not_fulltext(self):
        with self.assertRaises(a.AcquisitionError):
            a.parse_html(b"<main><h1>Abstract</h1><p>" + b"x" * 200 + b"</p></main>", "https://arxiv.org/html/2401.12345v1", paper=True)

    def test_metadata_only_has_no_invented_findings(self):
        result = e.extract({"metadata": {"abstract": "Synthetic claim 99%"}, "sections": []})
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["analysis_status"], "not_analyzed")

    def test_literal_findings_and_unverified_relationship(self):
        text = "Synthetic method evidence for unit testing only.\n\nSecond factual block."
        result = e.extract({"sections": [{"heading": "Method", "text": text,
                              "locator": {"type": "html", "source_url": "https://example.org"}}],
                            "links": [{"url": "https://github.com/example/example", "text": "Code"}]})
        for finding in result["findings"]:
            self.assertIn(finding["quote"], text)
            self.assertEqual(finding["claim_type"], "source_excerpt")
        self.assertFalse(result["relations"][0]["official_implementation"])
        self.assertEqual(result["experiments"], [])

    def test_github_search_cap_does_not_claim_exhaustion(self):
        with patch.object(a, "_json", return_value=({"items": [], "total_count": 1500, "incomplete_results": True}, {"headers": {}})):
            result = a.discover({"provider": "github", "query": "synthetic fixture"})
        self.assertFalse(result["exhausted"])
        self.assertTrue(result["coverage"]["needs_partition"])

    def test_direct_scope_is_one_candidate(self):
        result = a.discover({"provider": "arxiv", "url": "https://arxiv.org/abs/2401.12345v1"})
        self.assertTrue(result["exhausted"])
        self.assertEqual(len(result["candidates"]), 1)
        resumed = a.discover({"provider": "arxiv", "url": "https://arxiv.org/abs/2401.12345v1"}, result["cursor"])
        self.assertEqual(resumed["candidates"], [])

    def test_table_spans_keep_bleu_columns_and_partial_status(self):
        raw = b'''<article class="ltx_document"><h1>Synthetic fixture</h1>
        <h2>Results</h2><h3>Translation</h3><figure><figcaption>Table 1: synthetic unit fixture only</figcaption>
        <table><tr><th rowspan="2">Model</th><th colspan="2">BLEU</th></tr>
        <tr><th>EN-DE</th><th>EN-FR</th></tr>
        <tr><td>Synthetic</td><td>25.0</td><td>30.0</td></tr></table></figure>
        <p>These artificial values are only a marked unit-test fixture and do not describe any actual research output.</p></article>'''
        parsed = a.parse_html(raw, "https://example.org/fixture", paper=True)
        parsed["version"] = "unit-fixture-v1"
        result = e.extract(parsed)
        metrics = {row["metric"]: row for row in result["experiments"]}
        self.assertEqual(metrics["BLEU / EN-DE"]["value"], 25.0)
        self.assertEqual(metrics["BLEU / EN-FR"]["value"], 30.0)
        self.assertEqual(metrics["BLEU / EN-DE"]["comparison_status"], "temporarily_not_comparable")
        self.assertFalse(result["coverage"]["deep_analysis_complete"])

    def test_retry_after_accepts_http_date(self):
        with patch.object(a.time, "time", return_value=0):
            self.assertGreaterEqual(a._retry_delay("Thu, 01 Jan 1970 00:05:00 GMT"), 300)
        self.assertEqual(a._retry_delay("120"), 120)

    def test_robotics_boundary_filters_raw_page_without_losing_cursor(self):
        page = {"candidates": [
            {"url": "https://arxiv.org/abs/2401.00001v1", "kind": "paper", "title": "Embodied navigation", "metadata": {"abstract": "Synthetic test fixture"}},
            {"url": "https://arxiv.org/abs/2401.00002v1", "kind": "paper", "title": "Language modeling", "metadata": {}}],
            "cursor": {"start": 2}, "exhausted": False, "coverage": {"page_count": 2}}
        with patch.object(a, "_discover_page", return_value=page):
            result = a.discover({"provider": "arxiv", "query": "synthetic"})
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(result["cursor"], {"start": 2})
        self.assertEqual(result["coverage"]["excluded_count"], 1)
        self.assertEqual(result["coverage"]["upstream_page_count"], 2)
        with patch.object(a, "_discover_page", return_value={"candidates": page["candidates"] + [{"url": "https://example.org/robot", "title": "机器人研究", "metadata": {}}], "coverage": {}, "cursor": {}, "exhausted": True}):
            allowed = a.discover({"include_robotics": True})
        self.assertEqual(len(allowed["candidates"]), 2)
        self.assertEqual(allowed["coverage"]["excluded_count"], 0)

    def test_old_arxiv_version_does_not_inherit_latest_metadata_date(self):
        latest = {"title": "Changed latest title", "metadata": {"arxiv_id": "2401.00001v9", "version_at": "2030-01-01", "abstract": "latest abstract"}}
        html = b'<article class="ltx_document"><h1>Original v1 title</h1><h2>Method</h2><p>' + b'original method ' * 20 + b'</p></article>'
        def fake_fetch(url, _max_bytes):
            return {"body": b"feed" if "api/query" in url else html,
                    "url": url, "raw_sha256": "fixture-hash", "raw_path": "unit-fixture", "fetched_at": "unit-fixture"}
        with patch.object(a, "fetch", side_effect=fake_fetch), patch.object(a, "_arxiv_entries", return_value=([latest], 1)):
            document = a.acquire({"url": "https://arxiv.org/abs/2401.00001v1", "kind": "paper"})
        self.assertEqual(document["version"], "v1")
        self.assertEqual(document["title"], "Original v1 title")
        self.assertNotIn("version_at", document["metadata"])
        self.assertEqual(document["metadata"]["metadata_version_status"], "version_mismatch")


if __name__ == "__main__":
    unittest.main()
