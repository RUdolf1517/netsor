-- Page by receipt time, then aggregate versions only for the selected chats.
WITH page AS (
    SELECT chat, max(received_at) AS last
    FROM live_entries
    WHERE dialog=1 AND (?1=0 OR chat=?1)
    GROUP BY chat ORDER BY last DESC, chat LIMIT 7 OFFSET ?2
), messages AS (
    SELECT e.chat, e.origin, e.mid, count(*) AS versions,
           max(e.author=e.chat) AS incoming, min(e.received_at) AS first,
           sum(e.media) AS attachments, sum(e.missing_media IS NULL) AS unknown,
           sum(e.missing_media IS 1) AS missing_files,
           sum(e.missing_edit IS NOT NULL) AS missing_edits,
           sum(e.bundle_bytes) AS bytes, count(e.bundle_bytes) AS measured,
           max(e.deleted_at IS NOT NULL) AS deleted
    FROM page p JOIN live_entries e ON e.chat=p.chat
    WHERE e.dialog=1 GROUP BY e.chat,e.origin,e.mid
)
SELECT m.chat, s.label, json_object(
    'count', sum(versions), 'messages', count(*), 'incoming', sum(incoming),
    'first', min(first), 'last', p.last, 'days', s.days,
    'media', sum(attachments), 'deleted', sum(deleted),
    'missing_files', sum(missing_files), 'missing_edits', sum(missing_edits),
    'unknown', sum(unknown), 'bytes', sum(bytes), 'measured', sum(measured),
    'paused', coalesce(s.active=0 OR s.timed=1,1)
)
FROM messages m JOIN page p ON p.chat=m.chat LEFT JOIN sources s ON s.chat=m.chat
GROUP BY m.chat ORDER BY p.last DESC, m.chat
