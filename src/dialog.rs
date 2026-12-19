use crate::{
    crypto::{decode, master, open},
    security,
};
use anyhow::{Result, anyhow, ensure};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::{SqlitePool, query_as, query_scalar};

#[derive(Deserialize, Default)]
#[serde(rename_all = "snake_case")]
enum Scope {
    #[default]
    Dialog,
    Album,
    Timeline,
}

fn latest() -> i64 {
    i64::MAX
}

#[derive(Deserialize)]
pub struct Command<'a> {
    chat: i64,
    #[serde(default)]
    after: i64,
    #[serde(default)]
    start: i64,
    #[serde(default = "latest")]
    end: i64,
    #[serde(default)]
    scope: Scope,
    #[serde(default)]
    reference: &'a str,
    #[serde(borrow)]
    verify: Option<Vec<&'a str>>,
}

pub async fn handle(
    db: &SqlitePool,
    uid: i64,
    command: Command<'_>,
    output: &mut Option<std::fs::File>,
) -> Result<Value> {
    let Command {
        chat,
        after,
        start,
        end,
        scope,
        reference,
        verify,
    } = command;
    if chat <= 0
        || after < 0
        || start >= end
        || (!matches!(scope, Scope::Dialog) && reference.is_empty())
    {
        return Ok(json!({"error":"invalid"}));
    }
    let denied = json!({"error":"denied"});
    let ok = json!({"ok":true});
    if !security::unlocked(db, uid).await? {
        return Ok(denied);
    }
    let scope = match scope {
        Scope::Dialog => "dialog",
        Scope::Timeline => "timeline",
        Scope::Album => "album",
    };
    if let Some(ids) = verify {
        let found:i64=query_scalar("SELECT count(*) FROM live_entries WHERE chat=? AND (dialog OR event IS NOT NULL) AND id IN(SELECT value FROM json_each(?))")
                    .bind(chat).bind(serde_json::to_string(&ids)?).fetch_one(db).await?;
        if found != ids.len() as i64 {
            return Ok(denied);
        }
        return Ok(ok);
    }

    if after == 0 && !security::reserve_restore(db, uid).await? {
        return Ok(json!({"error":"limited"}));
    }
    type DialogRow = (i64, String, Vec<u8>, Option<Vec<u8>>);
    // Album members may arrive out of order. Use the Telegram message
    // number as cursor only for albums, keeping revision cursors intact.
    let row: Option<DialogRow> = if scope == "album" {
        query_as(
            "SELECT e.mid,e.id,e.wrapped,e.pending FROM live_entries e
                    JOIN live_entries a ON a.id=? AND a.origin=e.origin AND a.chat=e.chat
                    AND a.album=e.album WHERE a.deleted_at IS NOT NULL AND e.deleted_at IS NOT NULL
                    AND e.chat=? AND e.mid>? AND e.created>=? AND e.created<?
                    ORDER BY e.mid,e.rowid DESC LIMIT 1",
        )
        .bind(reference)
        .bind(chat)
        .bind(after)
        .bind(start)
        .bind(end)
        .fetch_optional(db)
        .await?
    } else {
        query_as(
            "SELECT e.rowid,e.id,e.wrapped,e.pending FROM live_entries e
                WHERE e.chat=?1 AND e.rowid>?2
                AND (CASE WHEN ?5='dialog' THEN e.received_at ELSE e.created END) >= ?3
                AND (CASE WHEN ?5='dialog' THEN e.received_at ELSE e.created END) < ?4
                AND ((?5='dialog' AND e.dialog) OR EXISTS(
                    SELECT 1 FROM live_entries a WHERE a.id=?6 AND a.event IS NOT NULL
                    AND a.chat=e.chat AND a.origin=e.origin AND ?5='timeline'
                    AND a.mid=e.mid AND (e.dialog OR e.event IS NOT NULL)))
                ORDER BY e.rowid LIMIT 1",
        )
        .bind(chat)
        .bind(after)
        .bind(start)
        .bind(end)
        .bind(scope)
        .bind(reference)
        .fetch_optional(db)
        .await?
    };
    let Some((cursor, id, wrapped, pending)) = row else {
        return Ok(ok);
    };
    let key = open(master()?, &id, &wrapped)?;
    let mut file = tempfile::tempfile()?;
    if let Some(bytes) = pending {
        use sha2::{Digest, Sha256};
        use std::io::Write;
        if let Ok(plain) = open(&key, &id, &bytes) {
            file.write_all(&plain)?;
        } else {
            let header = open(&key, &format!("stream:{id}"), &bytes)?;
            let (count, hash) = std::str::from_utf8(&header)?
                .split_once(' ')
                .ok_or(anyhow!("manifest"))?;
            let mut sha = Sha256::new();
            for n in 0..count.parse::<usize>()? {
                let plain = crate::blocks::load(db, &id, &key, n).await?;
                sha.update(&*plain);
                file.write_all(&plain)?;
            }
            ensure!(hex::encode(sha.finalize()) == hash);
        }
    } else {
        let count: i64 = query_scalar("SELECT count(*) FROM parts WHERE entry=?")
            .bind(&id)
            .fetch_one(db)
            .await?;
        let name = id.clone();
        let pool = db.clone();
        file = tokio::task::spawn_blocking(move || -> Result<std::fs::File> {
            let mut file = tempfile::tempfile()?;
            let load = |n: usize| {
                let part = query_scalar("SELECT pgn FROM parts WHERE entry=? AND n=?")
                    .bind(&name)
                    .bind(n as i64)
                    .fetch_one(&pool);
                Ok(tokio::runtime::Handle::current().block_on(part)?)
            };
            decode(&name, &key, count as usize, load, &mut file)?;
            Ok(file)
        })
        .await??;
    }
    if !security::unlocked(db, uid).await?
                || !query_scalar::<_, bool>(
                    "SELECT EXISTS(SELECT 1 FROM live_entries WHERE id=? AND (dialog OR event IS NOT NULL))",
                )
                .bind(&id)
                .fetch_one(db)
                .await?
            {
                return Ok(denied);
            }
    let size = file.metadata()?.len();
    *output = Some(file);
    Ok(json!({"after":cursor,"size":size,"id":id}))
}
