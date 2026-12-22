-- NULL means the original writer did not report attachment completeness.
ALTER TABLE entries ADD COLUMN missing_media INTEGER CHECK(missing_media IN (0,1));
ALTER TABLE entries ADD COLUMN bundle_bytes INTEGER CHECK(bundle_bytes>0);
CREATE INDEX dialog_messages ON entries(chat,origin,mid) WHERE dialog=1;
