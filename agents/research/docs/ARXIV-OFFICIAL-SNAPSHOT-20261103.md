# Official arXiv metadata bootstrap: verified distribution and boundaries

The official arXiv [bulk access page](https://info.arxiv.org/help/bulk_data.html)
links the [Cornell University arXiv dataset](https://www.kaggle.com/datasets/Cornell-University/arxiv).
This connector uses that public distribution as a historical metadata bootstrap.
It does not download papers, execute research code, or use Kaggle credentials.

## Frozen source manifest

The native anonymous metadata and file-list endpoints were fetched on 2026-11-03.
The frozen manifest is `config/arxiv_snapshot_manifest_310.json`; the corresponding
raw native probe evidence is named in that file.

| Field | Observed source value |
| --- | --- |
| Dataset / version | Cornell-University/arxiv / 310 |
| Dataset metadata timestamp | 2026-10-31T23:52:22.713Z |
| Dataset file timestamp | 2026-10-31T23:54:28.858Z |
| ZIP bytes | 1,878,831,586 |
| Sole member | arxiv-metadata-oai-snapshot.json |
| Uncompressed member bytes | 5,667,572,509 |
| Object ETag / source MD5 | 915bc237f919dc002b8d9d89985d94eb |
| Metadata license | CC0: Public Domain |

The license is a claim about the dataset metadata. It does not relicense linked
paper full text. The exact pinned download endpoint is in the manifest. Temporary
signed object redirects must never be printed in logs or reports.

Native HEAD returned 404. An actual anonymous GET succeeded through a 302 to the
public Google storage object and returned a ZIP. This discrepancy is preserved in
the probe evidence; HEAD alone was not used to infer that the source was missing.

## Durable execution

`migrations/018_bulk_snapshot.sql` adds independent asset and scan receipts while
preserving prior OAI checkpoints and research records. `bulk_snapshot_download`
downloads bounded 128 MiB HTTPS ranges into an explicitly new D-drive directory,
retains ETag/length, flushes each checkpoint, and resumes the same object. A
changed object or a server that ignores a nonzero resume offset is rejected.

Only after checking the full source MD5, computing the archive SHA-256, and
streaming all member bytes through ZIP CRC validation is the asset marked
`verified`. The original ZIP is retained. The 5.6 GB JSON member is never extracted
as an extra full file.

`bulk_snapshot_scan` reads the JSONL member with a bounded record size and bounded
dispatch batches. Its durable cursor includes line number and uncompressed member
offset. All source identities are audited in a D-drive SQLite file, while only
selected target or unknown-date identities enter the PostgreSQL snapshot ledger.
Every matching record is handed to normalization through immutable, hashed gzip
batch assets. Scope selection uses the configured category union and original
`versions[].created` v1 date. Unknown v1 dates remain explicit candidates.

The metadata proof includes snapshot version, archive SHA-256, member name,
one-based source line, byte offset, raw-line SHA-256, original version dates and
the pinned source URL. Source author names remain names with unverified identity;
this bootstrap does not invent merged researcher or institution identities.

## Acceptance boundary

A completed file download is not a completed database import. A completed archive
scan is not evidence that the current arXiv tail or all AI research is covered.
The snapshot timestamp is a source publication timestamp, not proof of the last
included submission date. The current official OAI overlap/tail and independent
category/month census remain separate requirements. Source parse failures,
unknown v1 dates and duplicate lines must remain visible. Full-text analysis and
independent experiment reproduction are separate capabilities and are not
claimed by these metadata receipts.

Read current byte, task and scan receipts with `python scripts/bulk_snapshot_status.py`.
Activate idempotently with `python scripts/configure_bulk_snapshot.py`.
