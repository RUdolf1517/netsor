use crate::{
    crypto::{master, open, seal},
    security,
};
use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Command<'a> {
    Mark {
        id: &'a str,
        #[serde(borrow)]
        tag: Option<&'a str>,
        favorite: Option<bool>,
    },
    Search {
        query: &'a str,
        before: Option<i64>,
    },
}

pub async fn handle(db: &SqlitePool, uid: i64, root: bool, command: Command<'_>) -> Result<Value> {
    let denied = json!({"error":"denied"});
    let allowed = "SELECT wrapped FROM live_entries e WHERE id=?1 AND event IS NOT NULL AND
        (?2 OR EXISTS(SELECT 1 FROM readers WHERE uid=?3 AND chat=e.chat))";
    if let Command::Mark { id, tag, favorite } = command {
        let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
        let Some(wrapped) = query_scalar::<_, Vec<u8>>(allowed)
            .bind(id)
            .bind(root)
            .bind(uid)
            .fetch_optional(&mut *tx)
            .await?
        else {
            return Ok(denied);
        };
        let key = open(master()?, id, &wrapped)?;
        if let Some(tag) = tag {
            ensure!(tag.len() <= 256);
            let value = if tag.is_empty() {
                None
            } else {
                Some(seal(&key, &format!("tag:{uid}:{id}"), tag.as_bytes())?)
            };
            query("INSERT INTO marks(entry,uid,tag) VALUES(?,?,?) ON CONFLICT(entry,uid) DO UPDATE SET tag=excluded.tag")
                .bind(id).bind(uid).bind(value).execute(&mut *tx).await?;
        }
        if let Some(favorite) = favorite {
            query("INSERT INTO marks(entry,uid,favorite) VALUES(?,?,?) ON CONFLICT(entry,uid) DO UPDATE SET favorite=excluded.favorite")
                .bind(id).bind(uid).bind(favorite).execute(&mut *tx).await?;
        }
        if tag.is_some() && query_scalar::<_,bool>("SELECT EXISTS(SELECT 1 FROM over_quota WHERE chat=(SELECT chat FROM entries WHERE id=?))").bind(id).fetch_one(&mut *tx).await? {
            return Ok(json!({"error":"quota"}));
        }
        let missing: bool = query_scalar("SELECT missing_edit IS NOT NULL FROM entries WHERE id=?")
            .bind(id)
            .fetch_one(&mut *tx)
            .await?;
        let album: bool = root
            && query_scalar::<_, bool>("SELECT album IS NOT NULL FROM entries WHERE id=?")
                .bind(id)
                .fetch_one(&mut *tx)
                .await?;
        let current: Option<(bool, Option<Vec<u8>>)> =
            query_as("SELECT favorite,tag FROM marks WHERE entry=? AND uid=?")
                .bind(id)
                .bind(uid)
                .fetch_optional(&mut *tx)
                .await?;
        let (favorite, tag) = current.unwrap_or_default();
        let tag = tag
            .map(|v| open(&key, &format!("tag:{uid}:{id}"), &v))
            .transpose()?;
        tx.commit().await?;
        return Ok(
            json!({"missing_edit":missing,"album":album,"favorite":favorite,"tag":tag.as_ref().and_then(|v|std::str::from_utf8(v).ok())}),
        );
    }
    let Command::Search {
        query: term,
        before,
    } = command
    else {
        return Ok(denied);
    };
    let needle = term.trim().to_lowercase();
    ensure!(!needle.is_empty() && term.len() <= 512);
    let mut before = before.unwrap_or(i64::MAX);
    let mut ids = Vec::new();
    type Row = (i64, String, Vec<u8>, Option<Vec<u8>>, Option<Vec<u8>>);
    // Decrypt bounded pages only. No plaintext index, filenames or query log.
    for _ in 0..10 {
        let rows: Vec<Row> = query_as(
            "SELECT e.rowid,e.id,e.wrapped,s.data,m.tag FROM live_entries e
           LEFT JOIN searchable s ON s.entry=e.id LEFT JOIN marks m ON m.entry=e.id AND m.uid=?1
           WHERE e.rowid<?2 AND event IS NOT NULL AND (s.data IS NOT NULL OR m.tag IS NOT NULL)
           AND (?3 OR EXISTS(SELECT 1 FROM readers WHERE uid=?1 AND chat=e.chat))
           ORDER BY e.rowid DESC LIMIT 50",
        )
        .bind(uid)
        .bind(before)
        .bind(root)
        .fetch_all(db)
        .await?;
        if rows.is_empty() {
            before = 0;
            break;
        }
        for (rowid, id, wrapped, data, tag) in rows {
            before = rowid;
            let key = open(master()?, &id, &wrapped)?;
            for (blob, context) in [
                (data, format!("search:{id}")),
                (tag, format!("tag:{uid}:{id}")),
            ] {
                if let Some(value) = blob
                    && std::str::from_utf8(&open(&key, &context, &value)?)?
                        .to_lowercase()
                        .contains(&needle)
                {
                    ids.push(id);
                    break;
                }
            }
            if ids.len() == 6 {
                break;
            }
        }
        if ids.len() == 6 {
            break;
        }
    }
    if !security::unlocked(db, uid).await? {
        return Ok(denied);
    }
    let mut rows = Vec::new();
    for id in ids {
        if query_scalar::<_, Vec<u8>>(allowed)
            .bind(&id)
            .bind(root)
            .bind(uid)
            .fetch_optional(db)
            .await?
            .is_some()
        {
            rows.push(id);
        }
    }
    Ok(json!({"rows":rows,"before":before}))
}
