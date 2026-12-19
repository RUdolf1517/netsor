-- Older archives only have the most recent event/retention clock.
ALTER TABLE entries ADD COLUMN received_at INTEGER;
ALTER TABLE entries ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0;
UPDATE entries AS e SET received_at=created,
 superseded=EXISTS(SELECT 1 FROM entries n WHERE n.origin=e.origin
   AND n.chat=e.chat AND n.mid=e.mid AND n.rowid>e.rowid);

-- A successor may be erased or expire independently of its predecessor.
-- AFTER INSERT also leaves duplicate deliveries (ON CONFLICT DO NOTHING) alone.
CREATE TRIGGER revision_history AFTER INSERT ON entries BEGIN
 UPDATE entries SET received_at=new.created WHERE rowid=new.rowid;
 UPDATE entries SET superseded=1 WHERE origin=new.origin AND chat=new.chat
   AND mid=new.mid AND rowid<new.rowid AND superseded=0;
END;
