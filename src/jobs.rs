use anyhow::{Result, anyhow};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

pub async fn handle(db: &SqlitePool, op: &str, r: &Value) -> Result<Value> {
    let num = |key: &str| r[key].as_i64().ok_or(anyhow!("integer"));
    let text = |key: &str| r[key].as_str().ok_or(anyhow!("text"));
    let chat = num("chat").unwrap_or(0);
    match op {
        "next" => {
            let row:Option<(String,i64,i64,Vec<u8>,i64,bool)>=query_as("SELECT entry,n,destination,pgn,created,graphics FROM parts p JOIN entries e ON p.entry=e.id CROSS JOIN config CROSS JOIN settings WHERE state=0 AND e.pending IS NULL AND created>unixepoch()-86400*retention_days AND deleted_at IS NOT NULL AND destination IS NOT NULL ORDER BY p.rowid LIMIT 1").fetch_optional(db).await?;
            if let Some((id, n, dest, bytes, created, graphics)) = row {
                let res =
                    query("UPDATE parts SET state=1,dest=? WHERE entry=? AND n=? AND state=0")
                        .bind(dest)
                        .bind(&id)
                        .bind(n)
                        .execute(db)
                        .await?;
                if res.rows_affected() == 1 {
                    return Ok(
                        json!({"id":id,"n":n,"chat":dest,"data":B64.encode(bytes),"created":created,"graphics":graphics}),
                    );
                }
            }
        }
        "graphic" => {
            query("INSERT INTO graphics VALUES(?,?,?)")
                .bind(text("id")?)
                .bind(chat)
                .bind(num("mid")?)
                .execute(db)
                .await?;
        }
        "ack" => {
            query("UPDATE parts SET state=2,sent=? WHERE entry=? AND n=? AND state=1")
                .bind(num("mid")?)
                .bind(text("id")?)
                .bind(num("n")?)
                .execute(db)
                .await?;
        }
        "retry" => {
            query("UPDATE parts SET state=0 WHERE entry=? AND state=1")
                .bind(text("id")?)
                .execute(db)
                .await?;
        }
        "uncertain" => {
            let ids: Vec<String> =
                query_scalar("SELECT DISTINCT entry FROM parts WHERE state=1 LIMIT 10")
                    .fetch_all(db)
                    .await?;
            return Ok(json!({"ids":ids}));
        }
        "cleanup" => {
            let rows: Vec<(i64, i64)> = query_as(
                "SELECT dest,sent FROM cleanup LEFT JOIN cleanup_retry USING(dest,sent)
                 WHERE due IS NULL OR due<=unixepoch() ORDER BY coalesce(due,0),dest,sent LIMIT 10",
            )
            .fetch_all(db)
            .await?;
            return Ok(json!({"rows":rows}));
        }
        "defer_cleanup" => {
            let first: bool = query_scalar(
                "SELECT NOT EXISTS(SELECT 1 FROM cleanup_retry WHERE dest=? AND sent=?)",
            )
            .bind(chat)
            .bind(num("mid")?)
            .fetch_one(db)
            .await?;
            query(
                "INSERT OR REPLACE INTO cleanup_retry(dest,sent,due)
                 SELECT dest,sent,unixepoch()+? FROM cleanup WHERE dest=? AND sent=?",
            )
            .bind(if first { 300 } else { 86400 })
            .bind(chat)
            .bind(num("mid")?)
            .execute(db)
            .await?;
            return Ok(json!({"first":first}));
        }
        "cleaned" => {
            query("DELETE FROM cleanup WHERE dest=? AND sent=?")
                .bind(chat)
                .bind(num("mid")?)
                .execute(db)
                .await?;
        }
        _ => return Ok(json!({"error":"invalid"})),
    }
    Ok(json!({"ok":true}))
}
