ALTER TABLE settings ADD COLUMN dialog INTEGER NOT NULL DEFAULT 0 CHECK(dialog IN (0,1));
ALTER TABLE entries ADD COLUMN dialog INTEGER NOT NULL DEFAULT 0;
-- Preserve legacy archives. Hide unconfirmed legacy captures from the archive.
UPDATE entries SET event=NULL WHERE deleted_at IS NULL;
CREATE INDEX entry_expiry ON entries(created);
CREATE INDEX entry_work ON entries(retry) WHERE pending IS NOT NULL AND deleted_at IS NOT NULL;
CREATE VIEW storage_usage AS
 SELECT chat, sum(length(wrapped)+coalesce(length(pending),0)+
 coalesce((SELECT sum(length(pgn)) FROM parts WHERE entry=e.id),0)) AS bytes
 FROM entries e GROUP BY chat;
CREATE VIEW over_quota AS
 SELECT chat FROM storage_usage,config WHERE destination IS NULL
 AND chat<>owner AND chat NOT IN (SELECT uid FROM admins) AND bytes>52428800;
