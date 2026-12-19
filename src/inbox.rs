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

// Only private withdrawals and read-only owner diagnostics may pass an
// unrelated backlog. Never prioritize callbacks, group consent or mixed updates.
fn control(data: &str, uid: i64, owner: i64) -> (bool, Option<i64>, bool) {
    let Ok(value) = serde_json::from_str::<Value>(data) else {
        return (false, None, false);
    };
    let callback = &value["callback_query"];
    if value["update_id"] == uid
        && value.as_object().is_some_and(|obj| obj.len() == 2)
        && callback["from"]["id"] == owner
        && callback["message"]["chat"]["id"] == owner
        && callback["message"]["chat"]["type"] == "private"
    {
        return (false, None, true);
    }
    let msg = &value["message"];
    let Some(sender) = msg["from"]["id"].as_i64() else {
        return (false, None, false);
    };
    if value["update_id"] != uid
        || value.as_object().is_none_or(|obj| obj.len() != 2)
        || sender <= 0
        || msg["chat"]["id"] != sender
        || msg["chat"]["type"] != "private"
        || !msg["sender_chat"].is_null()
    {
        return (false, None, false);
    }
    let command = msg["text"]
        .as_str()
        .unwrap_or("")
        .split(' ')
        .next()
        .unwrap_or("")
        .split('@')
        .next()
        .unwrap_or("");
    if command == "/stop" {
        return (true, Some(sender), true);
    }
    (
        sender == owner
            && matches!(
                command,
                "/inbox" | "/health" | "/queue" | "/diagnostics" | "/server"
            ),
        None,
        sender == owner && command.starts_with('/'),
    )
}

async fn unreadable(db: &SqlitePool, seq: i64) -> Result<()> {
    query("UPDATE inbox SET unreadable=1, attempts=attempts+1 WHERE seq=? AND state='pending' AND unreadable=0")
        .bind(seq).execute(db).await?;
    Ok(())
}

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Command<'a> {
    InboxPut {
        update_id: i64,
        payload: &'a str,
    },
    InboxRead {
        #[serde(default)]
        seq: i64,
        priority: Option<bool>,
    },
    InboxInvalid {
        seq: i64,
    },
    InboxClaim {
        seq: i64,
    },
    InboxDone {
        seq: i64,
    },
    InboxError {
        seq: i64,
        #[serde(default)]
        barrier: bool,
        #[serde(default)]
        permanent: bool,
    },
    InboxRetryDeletion {
        seq: i64,
    },
    InboxStatus,
    CleanupRetry,
}

pub async fn handle(db: &SqlitePool, owner: i64, command: Command<'_>) -> Result<Value> {
    use Command::*;
    let ok = json!({"ok":true});
    match command {
        InboxPut {
            update_id: uid,
            payload: data,
        } => {
            if data.len() > 4 * 1024 * 1024 {
                return Ok(json!({"error":"invalid"}));
            }
            if query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM inbox WHERE uid=?)")
                .bind(uid)
                .fetch_one(db)
                .await?
            {
                return Ok(ok);
            }
            let (priority, withdrawal, recovery) = control(data, uid, owner);
            let growth = data.len() as u64 * 2 + 65536;
            if !crate::health::available(db, growth, 0, recovery && data.len() <= 16384).await? {
                return Ok(json!({"error":"capacity"}));
            }
            let payload = seal(master()?, &format!("update:{uid}"), data.as_bytes())?;
            let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
            let added = query(
                "INSERT INTO inbox(uid,payload,priority) VALUES(?,?,?) ON CONFLICT(uid) DO NOTHING",
            )
            .bind(uid)
            .bind(payload)
            .bind(priority)
            .execute(&mut *tx)
            .await?
            .rows_affected();
            if added == 1
                && let Some(chat) = withdrawal
            {
                query("UPDATE sources SET active=0,consent=0 WHERE chat=?")
                    .bind(chat)
                    .execute(&mut *tx)
                    .await?;
                query("INSERT INTO withdrawals VALUES(?,unixepoch()) ON CONFLICT(chat) DO UPDATE SET created=unixepoch()")
                    .bind(chat).execute(&mut *tx).await?;
            }
            tx.commit().await?;
        }
        InboxRead { seq, priority } => {
            let sql = match priority {
                None => {
                    "SELECT seq,uid,payload FROM inbox WHERE state='pending' AND seq>=? ORDER BY seq LIMIT 8"
                }
                Some(false) => {
                    "SELECT seq,uid,payload FROM inbox WHERE state='pending' AND priority=0 AND seq>=? ORDER BY seq LIMIT 8"
                }
                Some(true) => {
                    "SELECT seq,uid,payload FROM inbox WHERE state='pending' AND priority=1 AND seq>=? ORDER BY unreadable,seq LIMIT 8"
                }
            };
            let rows: Vec<(i64, i64, Option<Vec<u8>>)> =
                query_as(sql).bind(seq).fetch_all(db).await?;
            let mut events = vec![];
            let mut blocked = None;
            for (id, uid, payload) in rows {
                let key = master()?;
                let plain =
                    payload.and_then(|bytes| open(key, &format!("update:{uid}"), &bytes).ok());
                let Some(data) = plain
                    .as_ref()
                    .and_then(|bytes| std::str::from_utf8(bytes).ok())
                else {
                    unreadable(db, id).await?;
                    blocked = Some(id);
                    if priority == Some(true) {
                        continue;
                    }
                    break;
                };
                events.push((id, data.to_owned()));
            }
            return Ok(json!({"events":events,"blocked":blocked}));
        }
        InboxInvalid { seq } => unreadable(db, seq).await?,
        InboxClaim { seq } => {
            let changed = query(
                "UPDATE inbox SET state='claimed',payload=NULL WHERE seq=? AND state='pending'",
            )
            .bind(seq)
            .execute(db)
            .await?;
            return Ok(json!({"claimed":changed.rows_affected()==1}));
        }
        InboxDone { seq } => {
            query("UPDATE inbox SET state='done',payload=NULL WHERE seq=?")
                .bind(seq)
                .execute(db)
                .await?;
        }
        InboxError {
            seq,
            barrier,
            permanent,
        } => {
            let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
            let attempts: Option<i64> =
                query_scalar("UPDATE inbox SET attempts=attempts+1 WHERE seq=? AND state='pending' RETURNING attempts")
                    .bind(seq).fetch_optional(&mut *tx).await?;
            let Some(attempts) = attempts else {
                return Ok(json!({"failed":true}));
            };
            let failed = !barrier && (attempts >= 5 || permanent);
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
        InboxRetryDeletion { seq } => {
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
        InboxStatus | CleanupRetry => {
            if !security::access(db, owner).await? {
                return Ok(json!({"error":"denied"}));
            }
            if matches!(command, CleanupRetry) {
                query("UPDATE cleanup_retry SET due=0").execute(db).await?;
            }
            let rows: Vec<(String, i64)> =
                query_as("SELECT state,count(*) FROM inbox GROUP BY state")
                    .fetch_all(db)
                    .await?;
            let blocked: Option<i64> =
                query_scalar("SELECT min(seq) FROM inbox WHERE state='pending' AND unreadable=1")
                    .fetch_one(db)
                    .await?;
            let deferred: i64 = query_scalar("SELECT count(*) FROM cleanup_retry")
                .fetch_one(db)
                .await?;
            let deletions:Vec<(i64,i64)>=query_as("SELECT seq,created FROM inbox
                WHERE state='failed' AND payload IS NOT NULL AND created>unixepoch()-172800 ORDER BY seq LIMIT 5")
                .fetch_all(db).await?;
            let stalled:Option<(i64,i64)>=query_as("SELECT created,attempts FROM inbox WHERE state='pending' AND attempts>0 ORDER BY seq LIMIT 1").fetch_optional(db).await?;
            return Ok(
                json!({"rows":rows,"blocked":blocked,"deferred":deferred,"deletions":deletions,"stalled":stalled}),
            );
        }
    }
    Ok(ok)
}
