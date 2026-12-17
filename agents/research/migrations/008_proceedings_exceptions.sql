ALTER TABLE proceedings_pages ADD COLUMN unmatched_records jsonb NOT NULL DEFAULT '[]';
ALTER TABLE proceedings_pages ADD COLUMN unparsed_records jsonb NOT NULL DEFAULT '[]';
