-- Existing interrupted deliveries remain available for manual review.
ALTER TABLE parts ADD COLUMN attempt INTEGER NOT NULL DEFAULT 0;
ALTER TABLE parts ADD COLUMN active_until INTEGER NOT NULL DEFAULT 0;
