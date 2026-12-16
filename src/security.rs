use crate::crypto::{master, open, seal};
use anyhow::{Result, anyhow, ensure};
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use rand::rngs::OsRng;
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};
use zeroize::Zeroizing;

static PIN_CHECK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

pub async fn unlocked(db: &SqlitePool, uid: i64) -> Result<bool, sqlx::Error> {
    query_scalar(
        "SELECT NOT EXISTS(SELECT 1 FROM pins WHERE uid=? AND unlocked_until<=unixepoch())",
    )
    .bind(uid)
    .fetch_one(db)
    .await
}

pub async fn pin(db: &SqlitePool, uid: i64, owner: i64, op: &str, input: &Value) -> Result<Value> {
    let _guard = PIN_CHECK.lock().await;
    let mut row=query_as::<_,(Vec<u8>,i64,i64)>("SELECT verifier,max(0,blocked_until-unixepoch()),max(0,unlocked_until-unixepoch()) FROM pins WHERE uid=?")
        .bind(uid).fetch_optional(db).await?;
    if op == "pin_state" {
        return Ok(match row {
            Some((_, wait, remaining)) => json!({"enabled":true,"locked":remaining==0,"wait":wait}),
            None => json!({"enabled":false,"locked":false,"wait":0}),
        });
    }
    if op == "lock" {
        query("UPDATE pins SET unlocked_until=0 WHERE uid=?")
            .bind(uid)
            .execute(db)
            .await?;
        return Ok(json!({"ok":true}));
    }
    if let Some((_, wait, _)) = &row
        && *wait > 0
    {
        return Ok(json!({"ok":false,"wait":wait}));
    }
    let code = Zeroizing::new(input["code"].as_str().unwrap_or("").to_string());
    ensure!(code.len() == 6 && code.bytes().all(|n| n.is_ascii_digit()));
    let context = format!("netsor:pin:{uid}");
    let event = if op == "pin_set" {
        let eligible:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM readers WHERE uid=? UNION ALL SELECT 1 FROM admins WHERE uid=?)")
            .bind(uid).bind(uid).fetch_one(db).await?;
        if row.is_some() || !(uid == owner || eligible) {
            return Ok(json!({"error":"denied"}));
        }
        let hash = tokio::task::spawn_blocking(move || {
            Argon2::default()
                .hash_password(code.as_bytes(), &SaltString::generate(&mut OsRng))
                .map(|h| Zeroizing::new(h.to_string()))
                .map_err(|_| anyhow!("pin hash"))
        })
        .await??;
        let verifier = seal(master()?, &context, hash.as_bytes())?;
        query("INSERT INTO pins(uid,verifier,unlocked_until) VALUES(?,?,unixepoch()+300)")
            .bind(uid)
            .bind(verifier)
            .execute(db)
            .await?;
        "pin_set"
    } else {
        let Some((verifier, _, _)) = row.take() else {
            return Ok(json!({"error":"denied"}));
        };
        let hash = open(master()?, &context, &verifier)?;
        let valid = tokio::task::spawn_blocking(move || {
            std::str::from_utf8(&hash)
                .ok()
                .and_then(|s| PasswordHash::new(s).ok())
                .is_some_and(|ph| {
                    Argon2::default()
                        .verify_password(code.as_bytes(), &ph)
                        .is_ok()
                })
        })
        .await?;
        if !valid {
            let wait: i64 = query_scalar(
                "UPDATE pins SET unlocked_until=0, failures=(failures+1)%5,
                blocked_until=CASE WHEN failures>=4 THEN unixepoch()+900 ELSE 0 END WHERE uid=?
                RETURNING max(0,blocked_until-unixepoch())",
            )
            .bind(uid)
            .fetch_one(db)
            .await?;
            query("INSERT INTO audit_events(actor,action) VALUES(?,'pin_failed')")
                .bind(uid)
                .execute(db)
                .await?;
            return Ok(json!({"ok":false,"wait":wait}));
        }
        if op == "pin_remove" {
            query("DELETE FROM pins WHERE uid=?")
                .bind(uid)
                .execute(db)
                .await?;
            "pin_remove"
        } else {
            query("UPDATE pins SET unlocked_until=unixepoch()+300,failures=0,blocked_until=0 WHERE uid=?").bind(uid).execute(db).await?;
            "unlock"
        }
    };
    query("INSERT INTO audit_events(actor,action) VALUES(?,?)")
        .bind(uid)
        .bind(event)
        .execute(db)
        .await?;
    Ok(json!({"ok":true}))
}

// Only interactive operations extend a session. Background capture and delivery
// must continue even when the owner has locked the interface.
pub async fn access(db: &SqlitePool, uid: i64) -> Result<bool, sqlx::Error> {
    if !unlocked(db, uid).await? {
        return Ok(false);
    }
    query(
        "UPDATE pins SET unlocked_until=unixepoch()+300 WHERE uid=? AND unlocked_until>unixepoch()",
    )
    .bind(uid)
    .execute(db)
    .await?;
    Ok(true)
}

pub async fn reserve_restore(db: &SqlitePool, uid: i64) -> Result<bool, sqlx::Error> {
    let result=query("INSERT INTO audit_events(actor,action) SELECT ?,'restore'
        WHERE (SELECT count(*) FROM audit_events WHERE actor=? AND action='restore' AND created>unixepoch()-60)<5")
        .bind(uid).bind(uid).execute(db).await?;
    Ok(result.rows_affected() == 1)
}
