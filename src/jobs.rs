use anyhow::Result;
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Command<'a> {
    Next,
    Graphic {
        id: &'a str,
        chat: i64,
        mid: i64,
    },
    Ack {
        id: &'a str,
        n: i64,
        mid: i64,
        chat: i64,
        attempt: i64,
    },
    Retry {
        id: &'a str,
        n: Option<i64>,
        attempt: Option<i64>,
    },
    RetryRender {
        id: &'a str,
    },
    Uncertain,
    Cleanup,
    DeferCleanup {
        chat: i64,
        mid: i64,
    },
    Cleaned {
        chat: i64,
        mid: i64,
    },
}

pub async fn handle(db: &SqlitePool, command: Command<'_>) -> Result<Value> {
    use Command::*;
    match command {
        Next => {
            if !crate::crypto::helper_ready() {
                return Ok(json!({"ok":true}));
            }
            let row:Option<(String,i64,i64,Vec<u8>,i64,bool)>=query_as("SELECT entry,n,destination,pgn,created,graphics FROM parts p JOIN live_entries e ON p.entry=e.id CROSS JOIN config CROSS JOIN settings WHERE state=0 AND p.render_due<=unixepoch() AND e.pending IS NULL  AND event IS NOT NULL AND destination IS NOT NULL ORDER BY p.rowid LIMIT 1").fetch_optional(db).await?;
            if let Some((id, n, dest, bytes, created, graphics)) = row {
                // Rendering is isolated and may take seconds. Recheck the
                // destination and expiry atomically before claiming delivery.
                let Ok(Ok(bytes)) =
                    tokio::task::spawn_blocking(move || crate::crypto::render(bytes)).await
                else {
                    if !crate::crypto::helper_ready() {
                        return Ok(json!({"ok":true}));
                    }
                    query(
                        "UPDATE parts SET state=CASE WHEN render_failures>=2 THEN 3 ELSE 0 END,
                           render_due=unixepoch()+CASE WHEN render_failures=0 THEN 10 ELSE 60 END,
                           render_failures=render_failures+1
                           WHERE entry=? AND n=? AND state=0 AND render_due<=unixepoch()",
                    )
                    .bind(id)
                    .bind(n)
                    .execute(db)
                    .await?;
                    return Ok(json!({"ok":true}));
                };
                let attempt = query_scalar::<_, i64>(
                    "UPDATE parts SET state=1,dest=?,attempt=attempt+1,
                     active_until=unixepoch()+600,render_failures=0,render_due=0
                     WHERE entry=? AND n=? AND state=0 AND render_due<=unixepoch()
                     AND (SELECT destination FROM config)=?
                     AND EXISTS(SELECT 1 FROM live_entries WHERE id=entry AND event IS NOT NULL)
                     RETURNING attempt",
                )
                .bind(dest)
                .bind(&id)
                .bind(n)
                .bind(dest)
                .fetch_optional(db)
                .await?;
                if let Some(attempt) = attempt {
                    return Ok(
                        json!({"attempt":attempt,"id":id,"n":n,"chat":dest,"data":B64.encode(bytes),"created":created,"graphics":graphics}),
                    );
                }
            }
        }
        Graphic { id, chat, mid } => {
            let mut tx = db.begin().await?;
            query(
                "INSERT OR IGNORE INTO graphics(entry,dest,sent)
                 SELECT id,?,? FROM live_entries WHERE id=?",
            )
            .bind(chat)
            .bind(mid)
            .bind(id)
            .execute(&mut *tx)
            .await?;
            query(
                "INSERT OR IGNORE INTO cleanup(dest,sent)
                 SELECT ?,? WHERE NOT EXISTS(SELECT 1 FROM graphics WHERE dest=? AND sent=?)",
            )
            .bind(chat)
            .bind(mid)
            .bind(chat)
            .bind(mid)
            .execute(&mut *tx)
            .await?;
            tx.commit().await?;
        }
        Ack {
            id,
            n,
            mid,
            chat,
            attempt,
        } => {
            let mut tx = db.begin().await?;
            let accepted = query(
                "UPDATE parts SET state=2,sent=?,active_until=0
                 WHERE entry=? AND n=? AND state=1 AND dest=? AND attempt=?
                 AND EXISTS(SELECT 1 FROM live_entries WHERE id=entry)",
            )
            .bind(mid)
            .bind(id)
            .bind(n)
            .bind(chat)
            .bind(attempt)
            .execute(&mut *tx)
            .await?
            .rows_affected();
            if accepted == 0 {
                // A duplicate receipt for an already recorded post is harmless.
                query(
                    "INSERT OR IGNORE INTO cleanup(dest,sent)
                     SELECT ?,? WHERE NOT EXISTS(SELECT 1 FROM parts WHERE dest=? AND sent=?)",
                )
                .bind(chat)
                .bind(mid)
                .bind(chat)
                .bind(mid)
                .execute(&mut *tx)
                .await?;
            }
            tx.commit().await?;
            return Ok(json!({"ok":true,"accepted":accepted == 1}));
        }
        Retry { id, n, attempt } => {
            // Only a rate-limit response for this exact attempt can end a live lease.
            query(
                "UPDATE parts SET state=0,active_until=0 WHERE entry=? AND state=1
                 AND ((? IS NULL AND active_until<=unixepoch() AND (? IS NULL OR n=?))
                      OR (attempt=? AND n=?))",
            )
            .bind(id)
            .bind(attempt)
            .bind(n)
            .bind(n)
            .bind(attempt)
            .bind(n)
            .execute(db)
            .await?;
        }
        RetryRender { id } => {
            query(
                "UPDATE parts SET state=0,render_failures=0,render_due=0 WHERE entry=? AND state=3",
            )
            .bind(id)
            .execute(db)
            .await?;
        }
        Uncertain => {
            let render: Vec<String> =
                query_scalar("SELECT DISTINCT entry FROM parts WHERE state=3 LIMIT 10")
                    .fetch_all(db)
                    .await?;
            let ids: Vec<String> = query_scalar(
                "SELECT DISTINCT entry FROM parts WHERE state=1 AND active_until<=unixepoch() LIMIT 10",
            )
            .fetch_all(db)
            .await?;
            return Ok(json!({"ids":ids,"render":render}));
        }
        Cleanup => {
            let rows: Vec<(i64, i64)> = query_as(
                "SELECT dest,sent FROM cleanup LEFT JOIN cleanup_retry USING(dest,sent)
                 WHERE due IS NULL OR due<=unixepoch() ORDER BY coalesce(due,0),dest,sent LIMIT 10",
            )
            .fetch_all(db)
            .await?;
            return Ok(json!({"rows":rows}));
        }
        DeferCleanup { chat, mid } => {
            let first: bool = query_scalar(
                "SELECT NOT EXISTS(SELECT 1 FROM cleanup_retry WHERE dest=? AND sent=?)",
            )
            .bind(chat)
            .bind(mid)
            .fetch_one(db)
            .await?;
            query(
                "INSERT OR REPLACE INTO cleanup_retry(dest,sent,due)
                 SELECT dest,sent,unixepoch()+? FROM cleanup WHERE dest=? AND sent=?",
            )
            .bind(if first { 300 } else { 86400 })
            .bind(chat)
            .bind(mid)
            .execute(db)
            .await?;
            return Ok(json!({"first":first}));
        }
        Cleaned { chat, mid } => {
            query("DELETE FROM cleanup WHERE dest=? AND sent=?")
                .bind(chat)
                .bind(mid)
                .execute(db)
                .await?;
        }
    }
    Ok(json!({"ok":true}))
}
