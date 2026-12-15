CREATE TABLE inbox (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL UNIQUE,
    payload BLOB,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','done','failed','claimed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX inbox_pending ON inbox(state,seq);
CREATE INDEX inbox_expiry ON inbox(created);
