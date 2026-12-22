use crate::crypto::*;
use anyhow::{Result, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_scalar};
use zeroize::Zeroizing;

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Command<'a> {
    Check {
        edit_mid: Option<i64>,
        edit_revision: Option<i64>,
        chat: i64,
        origin: &'a str,
        author: i64,
    },
    Deleted {
        chat: i64,
        origin: &'a str,
        mid: i64,
    },
    Save {
        chat: i64,
        origin: &'a str,
        author: i64,
        mid: i64,
        revision: i64,
        #[serde(default)]
        media: bool,
        missing_media: Option<bool>,
        #[serde(default)]
        edited: bool,
        #[serde(default)]
        size: usize,
        #[serde(borrow)]
        data: Option<&'a str>,
        #[serde(borrow)]
        album: Option<&'a str>,
        #[serde(borrow)]
        index: Option<&'a str>,
    },
}

pub async fn handle(
    db: &SqlitePool,
    command: Command<'_>,
    reader: &mut tokio::io::BufReader<&mut tokio::net::UnixStream>,
) -> Result<Value> {
    use Command::*;
    let (chat, origin, author) = match command {
        Check {
            chat,
            origin,
            author,
            ..
        }
        | Save {
            chat,
            origin,
            author,
            ..
        } => (chat, origin, author),
        Deleted { chat, origin, .. } => (chat, origin, chat),
    };
    // Checkpoint before taking the write lock. Existing revisions still
    // deduplicate inside the transaction even under storage pressure.
    let space = if let Save { size, data, .. } = command {
        let bytes = data.map_or(size, |b| b.len() / 4 * 3 + 28);
        crate::health::available(db, crate::health::expansion(bytes as u64), 0, false).await?
    } else {
        true
    };
    let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
    let dialog: bool = query_scalar("SELECT dialog FROM settings")
        .fetch_one(&mut *tx)
        .await?;
    let allowed:bool=query_scalar("SELECT EXISTS(
                SELECT 1 FROM sources s,config c,settings t WHERE s.chat=?1 AND active AND timed=0
                AND s.chat>0 AND s.chat<>c.owner AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=s.chat)
                AND c.attested_at IS NOT NULL AND c.connection=?2
                AND ((?3=s.chat AND (t.deletions OR t.edits OR t.dialog)) OR (?3=c.owner AND t.dialog)))")
                .bind(chat).bind(origin).bind(author).fetch_one(&mut *tx).await?;
    if !allowed {
        return Ok(json!({"allowed":false}));
    }
    match command {
        Check {
            edit_mid,
            edit_revision,
            ..
        } => {
            // Commit the observed edit before Telegram download or quota checks.
            if let (Some(mid), Some(revision)) = (edit_mid, edit_revision)
                && author == chat
            {
                query(
                    "UPDATE entries SET missing_edit=?4,
                       event=CASE WHEN (SELECT edits FROM settings) THEN 'edited' ELSE event END,
                       created=CASE WHEN event IS NULL AND (SELECT edits FROM settings)
                                    THEN unixepoch() ELSE created END
                       WHERE rowid=(SELECT max(rowid) FROM live_entries
                         WHERE chat=?1 AND mid=?2 AND origin=?3)
                       AND author=chat AND superseded=0 AND deleted_at IS NULL
                       AND (dialog OR event IS NOT NULL OR created>unixepoch()-86400)
                       AND NOT EXISTS(SELECT 1 FROM entries WHERE chat=?1 AND mid=?2
                         AND origin=?3 AND revision=?4)",
                )
                .bind(chat)
                .bind(mid)
                .bind(origin)
                .bind(revision)
                .execute(&mut *tx)
                .await?;
            }
            tx.commit().await?;
            Ok(json!({"allowed":true}))
        }
        Deleted { mid, .. } => {
            query(
                    "UPDATE entries SET deleted_at=unixepoch(),created=unixepoch(),event='deleted'
                    WHERE rowid=(SELECT max(rowid) FROM live_entries WHERE chat=? AND mid=? AND origin=?)
                    AND author=chat AND superseded=0 AND deleted_at IS NULL AND missing_edit IS NULL AND (dialog OR event IS NOT NULL OR created>unixepoch()-86400) AND (SELECT deletions FROM settings)",
                )
                .bind(chat)
                .bind(mid)
                .bind(origin)
                .execute(&mut *tx)
                .await?;
            tx.commit().await?;
            Ok(json!({"ok":true}))
        }
        Save {
            mid,
            revision,
            size,
            data,
            media,
            missing_media,
            edited,
            album,
            index,
            ..
        } => {
            let id = hex::encode(random::<12>());
            let key = Zeroizing::new(random::<32>());
            let mut bundle_bytes = size as i64;
            let pending = match (size, data) {
                (0, Some(encoded)) => {
                    let Ok(bytes) = B64.decode(encoded) else {
                        return Ok(json!({"error":"invalid"}));
                    };
                    if bytes.is_empty() || bytes.len() > 46 * 1024 * 1024 {
                        return Ok(json!({"error":"invalid"}));
                    }
                    bundle_bytes = bytes.len() as i64;
                    seal(&key[..], &id, &bytes)?
                }
                (1.., None) if size <= 46 * 1024 * 1024 => vec![0],
                _ => return Ok(json!({"error":"invalid"})),
            };
            let wrapped = seal(master()?, &id, &key[..])?;
            if query_scalar::<_,bool>("SELECT EXISTS(SELECT 1 FROM entries WHERE chat=? AND mid=? AND origin=? AND deleted_at IS NOT NULL)").bind(chat).bind(mid).bind(origin).fetch_one(&mut *tx).await? {
                    return Ok(json!({"added":0}));
                }

            let profile = Profile::configured()?;
            let added=query("INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,media,dialog,ecc,compressed,missing_media,bundle_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(origin,chat,mid,revision) DO NOTHING").bind(&id).bind(chat).bind(mid).bind(author).bind(revision).bind(origin).bind(wrapped).bind(pending).bind(media).bind(dialog).bind(profile.ecc).bind(profile.compressed).bind(missing_media).bind(bundle_bytes).execute(&mut *tx).await?.rows_affected();
            if added > 0 && !space {
                tx.rollback().await?;
                return Ok(json!({"error":"capacity"}));
            }
            if added > 0 && size != 0 {
                use tokio::io::AsyncWriteExt;
                reader.get_mut().write_all(b"{\"ready\":true}\n").await?;
                tokio::time::timeout(
                    std::time::Duration::from_secs(30),
                    receive(&mut tx, &id, &key[..], reader, size),
                )
                .await??;
            }
            if added > 0
                && let Some(album) = album
            {
                ensure!(!album.is_empty() && album.len() <= 128);
                query("UPDATE entries SET album=? WHERE id=?")
                    .bind(album)
                    .bind(&id)
                    .execute(&mut *tx)
                    .await?;
            }
            if added > 0
                && let Some(value) = index
                && !value.is_empty()
                && query_scalar::<_, bool>("SELECT search FROM settings")
                    .fetch_one(&mut *tx)
                    .await?
            {
                ensure!(value.len() <= 65536);
                query("INSERT INTO searchable(entry,data) VALUES(?,?)")
                    .bind(&id)
                    .bind(seal(&key[..], &format!("search:{id}"), value.as_bytes())?)
                    .execute(&mut *tx)
                    .await?;
            }
            if added > 0 {
                if edited && author == chat {
                    query("UPDATE entries SET missing_edit=NULL WHERE chat=? AND mid=? AND origin=? AND missing_edit=?")
                        .bind(chat).bind(mid).bind(origin).bind(revision)
                        .execute(&mut *tx).await?;
                    // Publish only the immediate predecessor and this revision.
                    // Exclude outgoing dialog records and expired capture buffers.
                    query("UPDATE entries SET event='edited',created=unixepoch()
                        WHERE event IS NULL AND author=chat AND (dialog OR created>unixepoch()-86400)
                        AND (id=?1 OR rowid=(SELECT max(rowid) FROM live_entries
                          WHERE chat=?2 AND mid=?3 AND origin=?4 AND id<>?1))
                        AND (SELECT edits FROM settings)")
                        .bind(&id).bind(chat).bind(mid).bind(origin)
                        .execute(&mut *tx).await?;
                }
                query("DELETE FROM entries WHERE chat=? AND mid=? AND origin=? AND id<>? AND event IS NULL AND dialog=0")
                        .bind(chat).bind(mid).bind(origin).bind(&id).execute(&mut *tx).await?;
                if query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM over_quota WHERE chat=?)")
                    .bind(chat)
                    .fetch_one(&mut *tx)
                    .await?
                {
                    return Ok(json!({"error":"quota"}));
                }
            }
            let id = if added == 0 {
                query_scalar::<_, String>(
                    "SELECT id FROM entries WHERE origin=? AND chat=? AND mid=? AND revision=?",
                )
                .bind(origin)
                .bind(chat)
                .bind(mid)
                .bind(revision)
                .fetch_one(&mut *tx)
                .await?
            } else {
                id
            };
            tx.commit().await?;
            Ok(json!({"id":id,"added":added}))
        }
    }
}
