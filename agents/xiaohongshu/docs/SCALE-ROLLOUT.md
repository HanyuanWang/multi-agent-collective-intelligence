# Scale rollout: live settings and actual-vs-target boundaries

This rollout retains the existing UI and data. Runtime policy is in throughput-policy.json; Qovia is disabled and is not a dependency of browser discovery, detail intake or public-source verification.

Observed causes: the old 200-detail/day ceiling, 20-call/day model ceiling, details starving new queries, small six-note calls, and per-loop idle time added on top of navigation waits. Current policy uses fair lanes, measured 8-second minimum normal navigation spacing, configurable 1500-detail/day budget, and 60 bounded model calls/day. Screening batches up to 24 texts; only promising material enters six-text deep extraction. Small batches accumulate first instead of repeatedly consuming one call for one note. Failed and interrupted calls count toward the cap.

The 1056 canonical query groups combine distinct technical concepts with 12 event intents. Known semantic aliases are grouped. Observed result fingerprints and Jaccard overlap are separately audited; planned query groups do not prove distinct recall. Month matrices have uncovered/partial status; the visible-page backend has no proven arbitrary-month completeness.

Execution is recorded in job_attempts and batch_runs. The active audit pairs searches with real detail intake and stops after 100 DISTINCT started queries or an actual access block. Started, successful, empty, failed and partial outcomes must be reported separately. Reaching that execution target is not full historical coverage.

At least 300 topic-screened real profile candidates have been observed; these are preliminary query/title-context candidates, not identity-verified accounts. Model-reviewed promising sources and externally identity-verified accounts remain separate categories.

public_verify.py stores raw official/media pages and field-level evidence. A name/amount string match is not whole-company or whole-event verification. All unconfirmed and conflicting fields remain pending. Authoritative pages can discuss cumulative financing rather than a single round; the verifier does not automatically equate those figures. Same-name sites are not merged into a legal entity without evidence.

Original data and earlier extraction mistakes are retained for audit. Invalid temporal/sentence names are excluded from candidate metrics. No synthetic accounts, notes, companies or financing events are used to meet targets. Tests are isolated.

Outputs: runtime/scale-delivery/report.md, report.json, executed_tasks.csv, remaining_tasks.csv, sources.csv, sample20.csv and field_verifications.csv. Regenerate with scale_report.py. Live API paths /api/scale/latest and /api/verification/fields are implemented; reload only after idle locks so active model calls are preserved.

Stage targets of 5000 relevant notes, 1000 useful leads and 300 identity-checked companies remain targets; do not infer achievement from discovered link counts or registry size.
