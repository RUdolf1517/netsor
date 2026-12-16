CREATE TABLE block_keys(chat INTEGER PRIMARY KEY, wrapped BLOB NOT NULL) STRICT;
CREATE TABLE blocks(chat INTEGER REFERENCES block_keys(chat), token TEXT, data BLOB NOT NULL,
 PRIMARY KEY(chat,token)) WITHOUT ROWID;
CREATE TABLE block_refs(entry TEXT, n INTEGER, chat INTEGER, token TEXT,
 PRIMARY KEY(entry,n), FOREIGN KEY(entry,n) REFERENCES chunks(entry,n) ON DELETE CASCADE,
 FOREIGN KEY(chat,token) REFERENCES blocks(chat,token)) WITHOUT ROWID;
CREATE INDEX block_links ON block_refs(chat,token);
CREATE TRIGGER collect_block AFTER DELETE ON block_refs BEGIN
 DELETE FROM blocks WHERE chat=old.chat AND token=old.token AND
 NOT EXISTS(SELECT 1 FROM block_refs WHERE chat=old.chat AND token=old.token);
 DELETE FROM block_keys WHERE chat=old.chat AND NOT EXISTS(SELECT 1 FROM blocks WHERE chat=old.chat);
END;
DROP VIEW storage_usage;
CREATE VIEW storage_usage AS SELECT e.chat,
 sum(length(e.wrapped)+coalesce(length(e.pending),0)
 +coalesce((SELECT sum(length(payload)) FROM chunks WHERE entry=e.id),0)
 +coalesce((SELECT length(data) FROM searchable WHERE entry=e.id),0)
 +coalesce((SELECT sum(length(tag)) FROM marks WHERE entry=e.id),0)
 +coalesce((SELECT sum(length(pgn)) FROM parts WHERE entry=e.id),0))
 + coalesce((SELECT sum(length(b.data)) FROM blocks b WHERE b.chat=e.chat),0)
 + coalesce((SELECT length(k.wrapped) FROM block_keys k WHERE k.chat=e.chat),0) AS bytes
 FROM entries e GROUP BY e.chat;
