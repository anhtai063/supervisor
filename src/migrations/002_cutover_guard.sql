ALTER TABLE legacy_imports ADD COLUMN legacy_cutoff TEXT;
ALTER TABLE legacy_imports ADD COLUMN first_safe_utc_day TEXT;
ALTER TABLE legacy_imports ADD COLUMN legacy_local_day TEXT;
ALTER TABLE legacy_imports ADD COLUMN legacy_calls INTEGER CHECK (legacy_calls >= 0);
