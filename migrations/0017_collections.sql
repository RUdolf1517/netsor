ALTER TABLE entries ADD COLUMN album TEXT;
CREATE INDEX album_members ON entries(chat,origin,album,mid) WHERE album IS NOT NULL;
DROP VIEW live_entries;
CREATE VIEW live_entries AS
 SELECT e.rowid AS rowid,e.* FROM entries e
 WHERE created>unixepoch()-86400*coalesce((SELECT days FROM sources WHERE chat=e.chat),(SELECT retention_days FROM settings));
