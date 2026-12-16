use crate::{crypto::*, security};
use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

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
            let attempts: i64 =
                query_scalar("UPDATE inbox SET attempts=attempts+1 WHERE seq=? RETURNING attempts")
                    .bind(seq)
                    .fetch_one(db)
                    .await?;
            if r["barrier"] != true && (attempts >= 5 || r["permanent"] == true) {
                query("UPDATE inbox SET state='failed',payload=NULL WHERE seq=?")
                    .bind(seq)
                    .execute(db)
                    .await?;
                return Ok(json!({"failed":true}));
            }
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
            return Ok(json!({"rows":rows,"deferred":deferred}));
        }
        _ => return Ok(json!({"error":"invalid"})),
    }
    Ok(ok)
}
