CREATE TABLE throughput (
    minute INTEGER PRIMARY KEY,
    completed INTEGER NOT NULL
);
CREATE TRIGGER record_throughput AFTER UPDATE OF pending ON entries
WHEN OLD.pending IS NOT NULL AND NEW.pending IS NULL
BEGIN
    INSERT INTO throughput VALUES(unixepoch()/60,1)
    ON CONFLICT(minute) DO UPDATE SET completed=completed+1;
    DELETE FROM throughput WHERE minute < unixepoch()/60-60;
END;
CREATE INDEX entries_pending_age ON entries(created) WHERE pending IS NOT NULL;
