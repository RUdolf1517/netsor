use crate::crypto::*;
use anyhow::{Result, anyhow, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};
use zeroize::Zeroizing;

pub async fn handle(db: &SqlitePool, owner: i64, r: Value) -> Result<Value> {
    let num = |key: &str| r[key].as_i64().ok_or(anyhow!("integer"));
    let text = |key: &str| r[key].as_str().ok_or(anyhow!("text"));
    let uid = num("user_id")?;
    let chat = num("chat").unwrap_or(0);
    let op = text("op")?;
    let root = uid == owner;
    let admin = root
        || query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM admins WHERE uid=?)")
            .bind(uid)
            .fetch_one(db)
            .await?;
    let denied = json!({"error":"denied"});
    let ok = json!({"ok":true});
    if uid <= 0 {
        return Ok(denied);
    }
    if matches!(
        op,
        "grant" | "restore" | "erase" | "source" | "consent" | "destination" | "retry"
    ) {
        query("INSERT INTO audit_events(action,actor) VALUES(?,?)")
            .bind(op)
            .bind(uid)
            .execute(db)
            .await?;
    }
    match op {
        "language" => {
            if let Some(lang) = r["lang"].as_str() {
                ensure!(matches!(lang, "ru" | "en"));
                query("INSERT INTO languages(uid,lang) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET lang=excluded.lang")
                    .bind(uid).bind(lang).execute(db).await?;
            }
            let lang: Option<String> = query_scalar("SELECT lang FROM languages WHERE uid=?")
                .bind(uid)
                .fetch_optional(db)
                .await?;
            return Ok(json!({"lang":lang}));
        }
        "status" => {
            let (connected, destination): (bool, Option<i64>) =
                query_as("SELECT connection IS NOT NULL,destination FROM config")
                    .fetch_one(db)
                    .await?;
            let (count,pending,failed,uncertain):(i64,i64,i64,i64)=query_as("SELECT count(*),count(pending),count(CASE WHEN failures>1 THEN 1 END),(SELECT count(*) FROM parts WHERE state=1) FROM entries").fetch_one(db).await?;
            return Ok(if root {
                json!({"root":true,"admin":true,"connected":connected,"destination":destination,"count":count,"pending":pending,"failed":failed,"uncertain":uncertain,"crypto":master().is_ok()})
            } else {
                json!({"admin":admin})
            });
        }
        "consent" if chat == uid => {
            query("INSERT INTO sources(chat,consent) VALUES(?,?) ON CONFLICT(chat) DO UPDATE SET consent=excluded.consent").bind(uid).bind(r["on"]==true).execute(db).await?;
            return Ok(ok);
        }
        "consent" if chat < 0 => {
            let sql = if r["on"] == true {
                "INSERT OR IGNORE INTO authors(chat,uid) VALUES(?,?)"
            } else {
                "DELETE FROM authors WHERE chat=? AND uid=?"
            };
            query(sql).bind(chat).bind(uid).execute(db).await?;
            return Ok(ok);
        }
        "source" if root || (admin && chat < 0) => {
            ensure!(chat != 0);
            query("INSERT INTO sources(chat,active) VALUES(?,?) ON CONFLICT(chat) DO UPDATE SET active=excluded.active").bind(chat).bind(r["on"]==true).execute(db).await?;
            return Ok(ok);
        }
        "list" => {
            let rows:Vec<(String,i64,i64,Option<String>,bool,bool)>=query_as("SELECT id,chat,created,event,pending IS NULL,author=? FROM entries WHERE (? OR author=? OR EXISTS(SELECT 1 FROM grants g WHERE g.chat=entries.chat AND g.uid=?)) AND (?=0 OR chat=?) AND (?='' OR event=?) AND (?='' OR id=?) AND (?='' OR date(created,'unixepoch')=?) AND (NOT ? OR media) ORDER BY rowid DESC LIMIT 6 OFFSET ?")
 .bind(uid).bind(root).bind(uid).bind(uid).bind(chat).bind(chat).bind(text("event").unwrap_or("")).bind(text("event").unwrap_or("")).bind(text("id").unwrap_or("")).bind(text("id").unwrap_or("")).bind(text("date").unwrap_or("")).bind(text("date").unwrap_or("")).bind(r["media"]==true).bind(num("offset").unwrap_or(0)).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "erase" => {
            query("DELETE FROM entries WHERE id=? AND (author=? OR ?)")
                .bind(text("id")?)
                .bind(uid)
                .bind(root)
                .execute(db)
                .await?;
            return Ok(ok);
        }
        "restore" => {
            let id = text("id")?.to_owned();
            let Some(wrapped)=query_scalar::<_,Vec<u8>>("SELECT wrapped FROM entries WHERE id=? AND pending IS NULL AND (? OR EXISTS(SELECT 1 FROM grants g WHERE g.uid=? AND g.chat=entries.chat))").bind(&id).bind(root).bind(uid).fetch_optional(db).await? else{return Ok(denied)};
            let key = open(master()?, &id, &wrapped)?;
            let parts = query_scalar("SELECT pgn FROM parts WHERE entry=? ORDER BY n")
                .bind(&id)
                .fetch_all(db)
                .await?;
            let name = id.clone();
            let data = tokio::task::spawn_blocking(move || decode(&name, &key, parts)).await??;
            // Decoding large archives can outlive a permission grant.
            let valid:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM entries WHERE id=? AND created>unixepoch()-86400*(SELECT retention_days FROM settings) AND (? OR EXISTS(SELECT 1 FROM grants g WHERE g.uid=? AND g.chat=entries.chat)))").bind(id).bind(root).bind(uid).fetch_one(db).await?;
            if !valid {
                return Ok(denied);
            }
            return Ok(json!({"data":B64.encode(data)}));
        }
        _ if !root => return Ok(denied),
        _ => {}
    }
    match op {
        "timer" => {
            query("UPDATE sources SET timed=? WHERE chat=? AND (chat<0 OR (SELECT connection FROM config)=?)").bind(r["on"]==true).bind(chat).bind(text("origin")?).execute(db).await?;
        }
        "connect" => {
            query("UPDATE config SET connection=?")
                .bind(r["origin"].as_str())
                .execute(db)
                .await?;
        }
        "destination" => {
            ensure!(chat < 0);
            query("UPDATE config SET destination=?")
                .bind(chat)
                .execute(db)
                .await?;
        }
        "sources" => {
            let rows: Vec<(i64, bool, bool)> =
                query_as("SELECT chat,active,consent FROM sources ORDER BY chat LIMIT 10 OFFSET ?")
                    .bind(num("offset").unwrap_or(0))
                    .fetch_all(db)
                    .await?;
            return Ok(json!({"rows":rows}));
        }
        "grant" => {
            let user = num("target")?;
            ensure!(user > 0);
            let sql = match (chat, r["on"] == true) {
                (0, true) => "INSERT OR IGNORE INTO admins(uid) VALUES(?1)",
                (0, false) => "DELETE FROM admins WHERE uid=?1",
                (_, true) => "INSERT OR IGNORE INTO grants(uid,chat) VALUES(?1,?2)",
                (_, false) => "DELETE FROM grants WHERE uid=?1 AND chat=?2",
            };
            let mut q = query(sql).bind(user);
            if chat != 0 {
                q = q.bind(chat);
            }
            q.execute(db).await?;
        }
        "check" | "save" | "deleted" => {
            let origin = text("origin")?;
            let author = num("author").unwrap_or(0);
            let allowed:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM sources s,config c WHERE s.chat=? AND active AND timed=0 AND s.chat IS NOT destination AND ((s.chat>0 AND consent AND c.connection=? AND ? IN(s.chat,c.owner)) OR (s.chat<0 AND ?='' AND EXISTS(SELECT 1 FROM authors WHERE chat=s.chat AND uid=?))))").bind(chat).bind(origin).bind(if op=="deleted"{chat}else{author}).bind(origin).bind(author).fetch_one(db).await?;
            if !allowed || op == "check" {
                return Ok(json!({"allowed":allowed}));
            }
            let mid = num("mid")?;
            if op == "deleted" {
                query("UPDATE entries SET event='deleted' WHERE event IS NULL AND chat=? AND mid=? AND origin=? AND (SELECT deletions FROM settings)").bind(chat).bind(mid).bind(origin).execute(db).await?;
            } else {
                let id = hex::encode(random::<12>());
                let key = Zeroizing::new(random::<32>());
                let bytes = B64.decode(text("data")?)?;
                ensure!(!bytes.is_empty() && bytes.len() <= 46 * 1024 * 1024);
                let wrapped = seal(master()?, &id, &key[..])?;
                let pending = seal(&key[..], &id, &bytes)?;
                let mut tx = db.begin().await?;
                let added=query("INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,media) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(origin,chat,mid,revision) DO NOTHING").bind(&id).bind(chat).bind(mid).bind(author).bind(num("revision")?).bind(origin).bind(wrapped).bind(pending).bind(r["media"]==true).execute(&mut *tx).await?.rows_affected();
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
                tx.commit().await?;
                return Ok(json!({"id":id,"added":added}));
            }
        }
        "next" => {
            let row:Option<(String,i64,i64,Vec<u8>,i64,bool)>=query_as("SELECT entry,n,destination,pgn,created,graphics FROM parts p JOIN entries e ON p.entry=e.id CROSS JOIN config CROSS JOIN settings WHERE state=0 AND created>unixepoch()-86400*retention_days AND event IS NOT NULL AND destination IS NOT NULL ORDER BY p.rowid LIMIT 1").fetch_optional(db).await?;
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
            let rows: Vec<(i64, i64)> = query_as("SELECT dest,sent FROM cleanup LIMIT 10")
                .fetch_all(db)
                .await?;
            return Ok(json!({"rows":rows}));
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
    Ok(ok)
}
