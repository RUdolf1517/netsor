ALTER TABLE settings ADD COLUMN opt_in INTEGER NOT NULL DEFAULT 0 CHECK(opt_in IN (0,1));
ALTER TABLE settings ADD COLUMN search INTEGER NOT NULL DEFAULT 0 CHECK(search IN (0,1));
ALTER TABLE sources ADD COLUMN days INTEGER CHECK(days BETWEEN 1 AND 3650);
ALTER TABLE grants ADD COLUMN expires INTEGER;
CREATE VIEW readers AS SELECT uid,chat,expires FROM grants WHERE expires IS NULL OR expires>unixepoch();
CREATE VIEW live_entries AS
 SELECT e.rowid AS rowid,e.* FROM entries e
 WHERE created>unixepoch()-86400*coalesce((SELECT days FROM sources WHERE chat=e.chat),(SELECT retention_days FROM settings));
CREATE TABLE marks(entry TEXT REFERENCES entries(id) ON DELETE CASCADE, uid INTEGER NOT NULL,
 favorite INTEGER NOT NULL DEFAULT 0, tag BLOB, PRIMARY KEY(entry,uid)) STRICT;
CREATE INDEX marks_by_user ON marks(uid,favorite);
CREATE TABLE searchable(entry TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE, data BLOB NOT NULL) STRICT;
CREATE TRIGGER disable_search AFTER UPDATE OF search ON settings WHEN new.search=0
BEGIN DELETE FROM searchable; END;
