CREATE TABLE chunks (
    entry TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    n INTEGER NOT NULL,
    payload BLOB NOT NULL,
    PRIMARY KEY(entry,n)
) WITHOUT ROWID;
CREATE TRIGGER chunks_finished AFTER UPDATE OF pending ON entries
WHEN NEW.pending IS NULL
BEGIN
    DELETE FROM chunks WHERE entry=NEW.id;
END;
