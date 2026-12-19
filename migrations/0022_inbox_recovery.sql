ALTER TABLE inbox ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE inbox ADD COLUMN unreadable INTEGER NOT NULL DEFAULT 0;
CREATE INDEX inbox_lane ON inbox(priority,seq) WHERE state='pending';
