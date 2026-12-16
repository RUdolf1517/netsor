DROP VIEW storage_usage;
CREATE VIEW storage_usage AS
 SELECT chat, sum(length(wrapped)+coalesce(length(pending),0)+
 coalesce((SELECT sum(length(payload)) FROM chunks WHERE entry=e.id),0)+
 coalesce((SELECT sum(length(pgn)) FROM parts WHERE entry=e.id),0)) AS bytes
 FROM entries e GROUP BY chat;
