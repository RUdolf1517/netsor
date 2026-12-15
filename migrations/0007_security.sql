CREATE TABLE pins (
    uid INTEGER PRIMARY KEY,
    verifier BLOB NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0,
    blocked_until INTEGER NOT NULL DEFAULT 0,
    unlocked_until INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX audit_by_actor ON audit_events(actor,action,created);
CREATE INDEX audit_by_date ON audit_events(created);
ALTER TABLE entries ADD COLUMN deleted_at INTEGER;
UPDATE entries SET deleted_at=created WHERE event='deleted';
ALTER TABLE sources ADD COLUMN label BLOB;
ALTER TABLE config ADD COLUMN attested_at INTEGER;
CREATE TABLE withdrawals(chat INTEGER PRIMARY KEY, created INTEGER NOT NULL);
INSERT INTO withdrawals(chat,created) SELECT chat,unixepoch() FROM sources WHERE chat>0 AND consent=0;
UPDATE sources SET active=0 WHERE chat IN (SELECT chat FROM withdrawals);
