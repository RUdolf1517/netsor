CREATE TABLE cleanup_retry (
    dest INTEGER NOT NULL,
    sent INTEGER NOT NULL,
    due INTEGER NOT NULL,
    PRIMARY KEY (dest, sent)
);
CREATE TRIGGER cleanup_retry_done AFTER DELETE ON cleanup
BEGIN
    DELETE FROM cleanup_retry WHERE dest=OLD.dest AND sent=OLD.sent;
END;
