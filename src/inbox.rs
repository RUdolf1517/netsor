use crate::{crypto::*, security};
use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

// Only a deletion notification may survive a terminal failure. Never retain
// or replay an arbitrary command, callback, or mixed Telegram update.
fn deletion_only(uid: i64, payload: &[u8]) -> Result<bool> {
    let raw = open(master()?, &format!("update:{uid}"), payload)?;
    let Ok(Value::Object(update)) = serde_json::from_slice(&raw) else {
        return Ok(false);
    };
    Ok(update.len() == 2
        && update.get("update_id").and_then(Value::as_i64) == Some(uid)
        && update
            .get("deleted_business_messages")
            .is_some_and(Value::is_object))
}

pub async fn handle(db: &SqlitePool, owner: i64, op: &str, r: &Value) -> Result<Value> {
    let seq = r["seq"].as_i64().unwrap_or_default();
    let ok = json!({"ok":true});
    match op {
        "inbox_put" => {
            let uid = r["update_id"].as_i64().ok_or(anyhow::anyhow!("update"))?;
            let data = r["payload"].as_str().ok_or(anyhow::anyhow!("payload"))?;
            ensure!(data.len() <= 4 * 1024 * 1024);
            if !crate::health::available(data.len() as u64 * 2 + 65536, 0)? {
                return Ok(json!({"error":"capacity"}));
            }
            let payload = seal(master()?, &format!("update:{uid}"), data.as_bytes())?;
            query("INSERT INTO inbox(uid,payload) VALUES(?,?) ON CONFLICT(uid) DO NOTHING")
                .bind(uid)
                .bind(payload)
                .execute(db)
                .await?;
        }
        "inbox_read" => {
            let rows: Vec<(i64, i64, Vec<u8>)> = query_as(
                "SELECT seq,uid,payload FROM inbox WHERE state='pending' AND seq>=?
                 ORDER BY seq LIMIT 8",
            )
            .bind(seq)
            .fetch_all(db)
            .await?;
            let mut events = vec![];
            for (id, uid, payload) in rows {
                let plain = open(master()?, &format!("update:{uid}"), &payload)?;
                events.push((id, std::str::from_utf8(&plain)?.to_owned()));
            }
            return Ok(json!({"events":events}));
        }
        "inbox_claim" => {
            let changed = query(
                "UPDATE inbox SET state='claimed',payload=NULL WHERE seq=? AND state='pending'",
            )
            .bind(seq)
            .execute(db)
            .await?;
            return Ok(json!({"claimed":changed.rows_affected()==1}));
        }
        "inbox_done" => {
            query("UPDATE inbox SET state='done',payload=NULL WHERE seq=?")
                .bind(seq)
                .execute(db)
                .await?;
        }
        "inbox_error" => {
            let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
            let attempts: Option<i64> =
                query_scalar("UPDATE inbox SET attempts=attempts+1 WHERE seq=? AND state='pending' RETURNING attempts")
                    .bind(seq).fetch_optional(&mut *tx).await?;
            let Some(attempts) = attempts else {
                return Ok(json!({"failed":true}));
            };
            let failed = r["barrier"] != true && (attempts >= 5 || r["permanent"] == true);
            if failed {
                let (uid, payload): (i64, Vec<u8>) =
                    query_as("SELECT uid,payload FROM inbox WHERE seq=?")
                        .bind(seq)
                        .fetch_one(&mut *tx)
                        .await?;
                let keep = deletion_only(uid, &payload)?;
                query("UPDATE inbox SET state='failed',payload=CASE WHEN ? THEN payload END WHERE seq=?")
                    .bind(keep).bind(seq).execute(&mut *tx).await?;
            }
            tx.commit().await?;
            return Ok(json!({"failed":failed}));
        }
        "inbox_retry_deletion" => {
            if !security::access(db, owner).await? {
                return Ok(json!({"error":"denied"}));
            }
            // A new sequence places the retry after the scheduler cursor and
            // any intervening consent changes. Preserve Telegram deduplication.
            let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
            let row: Option<(i64, Vec<u8>, i64)> = query_as(
                "DELETE FROM inbox WHERE seq=? AND state='failed' AND payload IS NOT NULL
                 AND created>unixepoch()-172800 RETURNING uid,payload,created",
            )
            .bind(seq)
            .fetch_optional(&mut *tx)
            .await?;
            let Some((uid, payload, created)) = row else {
                return Ok(json!({"queued":false}));
            };
            ensure!(deletion_only(uid, &payload)?);
            query("INSERT INTO inbox(uid,payload,created) VALUES(?,?,?)")
                .bind(uid)
                .bind(payload)
                .bind(created)
                .execute(&mut *tx)
                .await?;
            tx.commit().await?;
            return Ok(json!({"queued":true}));
        }
        "inbox_status" | "cleanup_retry" => {
            if !security::access(db, owner).await? {
                return Ok(json!({"error":"denied"}));
            }
            if op == "cleanup_retry" {
                query("UPDATE cleanup_retry SET due=0").execute(db).await?;
            }
            let rows: Vec<(String, i64)> =
                query_as("SELECT state,count(*) FROM inbox GROUP BY state")
                    .fetch_all(db)
                    .await?;
            let deferred: i64 = query_scalar("SELECT count(*) FROM cleanup_retry")
                .fetch_one(db)
                .await?;
            let deletions:Vec<(i64,i64)>=query_as("SELECT seq,created FROM inbox
                WHERE state='failed' AND payload IS NOT NULL AND created>unixepoch()-172800 ORDER BY seq LIMIT 5")
                .fetch_all(db).await?;
            let stalled:Option<(i64,i64)>=query_as("SELECT created,attempts FROM inbox WHERE state='pending' AND attempts>0 ORDER BY seq LIMIT 1").fetch_optional(db).await?;
            return Ok(
                json!({"rows":rows,"deferred":deferred,"deletions":deletions,"stalled":stalled}),
            );
        }
        _ => return Ok(json!({"error":"invalid"})),
    }
    Ok(ok)
}
