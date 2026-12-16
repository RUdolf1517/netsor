ALTER TABLE entries ADD COLUMN codec TEXT NOT NULL DEFAULT 'f666d2b46e13423077bd0984588ebbc6ca177dff';
ALTER TABLE entries ADD COLUMN format INTEGER NOT NULL DEFAULT 2 CHECK(format=2);
ALTER TABLE entries ADD COLUMN ecc INTEGER NOT NULL DEFAULT 0 CHECK(ecc BETWEEN 0 AND 8);
ALTER TABLE entries ADD COLUMN compressed INTEGER NOT NULL DEFAULT 0 CHECK(compressed IN (0,1));
DROP VIEW live_entries;
CREATE VIEW live_entries AS
 SELECT e.rowid AS rowid,e.* FROM entries e
 WHERE created>unixepoch()-86400*coalesce((SELECT days FROM sources WHERE chat=e.chat),(SELECT retention_days FROM settings));
ALTER TABLE entries ADD COLUMN encoding INTEGER NOT NULL DEFAULT 0;
