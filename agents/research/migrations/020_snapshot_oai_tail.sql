CREATE TABLE snapshot_oai_tails (
 campaign_id text NOT NULL REFERENCES historical_campaigns(id),
 snapshot_id text NOT NULL REFERENCES bulk_snapshot_assets(id),
 category text NOT NULL,
 partition_id text NOT NULL REFERENCES historical_partitions(id),
 overlap_days integer NOT NULL CHECK(overlap_days>=7),
 source_snapshot_time timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(campaign_id,snapshot_id,category),
 UNIQUE(partition_id)
);
