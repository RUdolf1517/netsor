use crate::crypto::*;
use anyhow::{Result, anyhow, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_scalar};
use zeroize::Zeroizing;

pub async fn handle(
    db: &SqlitePool,
    op: &str,
    r: &Value,
    reader: &mut tokio::io::BufReader<&mut tokio::net::UnixStream>,
) -> Result<Value> {
    let num = |key: &str| r[key].as_i64().ok_or(anyhow!("integer"));
    let text = |key: &str| r[key].as_str().ok_or(anyhow!("text"));
    let chat = num("chat")?;
    let origin = text("origin")?;
    let author = num("author").unwrap_or(0);
    let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
    let dialog: bool = query_scalar("SELECT dialog FROM settings")
        .fetch_one(&mut *tx)
        .await?;
    let allowed:bool=query_scalar("SELECT EXISTS(
                SELECT 1 FROM sources s,config c,settings t WHERE s.chat=?1 AND active AND timed=0
                AND s.chat>0 AND s.chat<>c.owner AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=s.chat)
                AND c.attested_at IS NOT NULL AND c.connection=?2
                AND ((?3=s.chat AND (t.deletions OR t.dialog)) OR (?3=c.owner AND t.dialog)))")
                .bind(chat).bind(origin).bind(if op=="deleted"{chat}else{author}).fetch_one(&mut *tx).await?;
    if !allowed || op == "check" {
        return Ok(json!({"allowed":allowed}));
    }
    let mid = num("mid")?;
    if op == "deleted" {
        query(
                    "UPDATE entries SET deleted_at=unixepoch(),created=unixepoch(),event='deleted'
                    WHERE rowid=(SELECT max(rowid) FROM live_entries WHERE chat=? AND mid=? AND origin=?)
                    AND author=chat AND deleted_at IS NULL AND (dialog OR created>unixepoch()-86400) AND (SELECT deletions FROM settings)",
                )
                .bind(chat)
                .bind(mid)
                .bind(origin)
                .execute(&mut *tx)
                .await?;
        tx.commit().await?;
    } else {
        let id = hex::encode(random::<12>());
        let key = Zeroizing::new(random::<32>());
        let size = r["size"].as_u64().unwrap_or(0) as usize;
        let pending = if size == 0 {
            let bytes = B64.decode(text("data")?)?;
            ensure!(!bytes.is_empty() && bytes.len() <= 46 * 1024 * 1024);
            seal(&key[..], &id, &bytes)?
        } else {
            ensure!(size <= 46 * 1024 * 1024);
            vec![0]
        };
        let pending_size = pending.len();
        let wrapped = seal(master()?, &id, &key[..])?;
        if query_scalar::<_,bool>("SELECT EXISTS(SELECT 1 FROM entries WHERE chat=? AND mid=? AND origin=? AND deleted_at IS NOT NULL)").bind(chat).bind(mid).bind(origin).fetch_one(&mut *tx).await? {
                    return Ok(json!({"added":0}));
                }

        let profile = Profile::configured()?;
        let added=query("INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,media,dialog,ecc,compressed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(origin,chat,mid,revision) DO NOTHING").bind(&id).bind(chat).bind(mid).bind(author).bind(num("revision")?).bind(origin).bind(wrapped).bind(pending).bind(r["media"]==true).bind(dialog).bind(profile.ecc).bind(profile.compressed).execute(&mut *tx).await?.rows_affected();
        let growth = crate::health::expansion(size.max(pending_size) as u64);
        if added > 0 && !crate::health::available(growth, 0)? {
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
            && let Some(album) = r["album"].as_str()
        {
            ensure!(!album.is_empty() && album.len() <= 128);
            query("UPDATE entries SET album=? WHERE id=?")
                .bind(album)
                .bind(&id)
                .execute(&mut *tx)
                .await?;
        }
        if added > 0
            && let Some(value) = r["index"].as_str()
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
            query("DELETE FROM entries WHERE chat=? AND mid=? AND origin=? AND id<>? AND deleted_at IS NULL AND dialog=0")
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
            .bind(num("revision")?)
            .fetch_one(&mut *tx)
            .await?
        } else {
            id
        };
        tx.commit().await?;
        return Ok(json!({"id":id,"added":added}));
    }
    Ok(json!({"ok":true}))
}
