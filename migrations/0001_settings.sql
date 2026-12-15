CREATE TABLE settings (
 id INTEGER PRIMARY KEY CHECK(id=1),
 graphics INTEGER NOT NULL DEFAULT 0 CHECK(graphics IN (0,1)),
 edits INTEGER NOT NULL DEFAULT 1 CHECK(edits IN (0,1)),
 deletions INTEGER NOT NULL DEFAULT 1 CHECK(deletions IN (0,1)),
 media INTEGER NOT NULL DEFAULT 1 CHECK(media IN (0,1)),
 retention_days INTEGER NOT NULL CHECK(retention_days BETWEEN 1 AND 3650),
 markdown_threshold INTEGER NOT NULL CHECK(markdown_threshold BETWEEN 1 AND 100000)
) STRICT;
