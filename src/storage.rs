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
    let allowed:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM sources s,config c WHERE s.chat=? AND active AND timed=0 AND s.chat IS NOT destination AND ((s.chat>0 AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=s.chat) AND c.attested_at IS NOT NULL AND c.connection=? AND ? IN(s.chat,c.owner)) OR (s.chat<0 AND ?='' AND EXISTS(SELECT 1 FROM authors WHERE chat=s.chat AND uid=?))))").bind(chat).bind(origin).bind(if op=="deleted"{chat}else{author}).bind(origin).bind(author).fetch_one(db).await?;
    if !allowed || op == "check" {
        return Ok(json!({"allowed":allowed}));
    }
    let mid = num("mid")?;
    if op == "deleted" {
        query(
            "UPDATE entries SET deleted_at=unixepoch(),event=coalesce(event,'deleted')
            WHERE rowid=(SELECT max(rowid) FROM entries WHERE chat=? AND mid=? AND origin=?)
            AND deleted_at IS NULL AND (SELECT deletions FROM settings)",
        )
        .bind(chat)
        .bind(mid)
        .bind(origin)
        .execute(db)
        .await?;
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
        let mut tx = db.begin().await?;
        let added=query("INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,media) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(origin,chat,mid,revision) DO NOTHING").bind(&id).bind(chat).bind(mid).bind(author).bind(num("revision")?).bind(origin).bind(wrapped).bind(pending).bind(r["media"]==true).execute(&mut *tx).await?.rows_affected();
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
        if added > 0 && r["edited"] == true {
            let edits: bool = query_scalar("SELECT edits FROM settings")
                .fetch_one(&mut *tx)
                .await?;
            let sql = if edits {
                "UPDATE entries SET event='edited' WHERE chat=? AND mid=? AND origin=? AND event IS NULL"
            } else {
                "DELETE FROM entries WHERE chat=? AND mid=? AND origin=? AND id<>? AND event IS NULL"
            };
            let mut q = query(sql).bind(chat).bind(mid).bind(origin);
            if !edits {
                q = q.bind(&id);
            }
            q.execute(&mut *tx).await?;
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
