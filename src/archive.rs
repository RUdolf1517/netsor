use crate::{crypto::*, security};
use anyhow::{Result, anyhow, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};
use zeroize::Zeroizing;

type ArchiveRow = (
    String,
    i64,
    i64,
    Option<String>,
    bool,
    bool,
    bool,
    bool,
    i64,
    i64,
);

fn protect_label(chat: i64, r: &Value) -> Result<Option<Vec<u8>>> {
    let Some(name) = r["label"].as_str() else {
        return Ok(None);
    };
    let name: String = name.chars().filter(|c| !c.is_control()).take(80).collect();
    if name.is_empty() {
        return Ok(None);
    }
    Ok(Some(seal(
        master()?,
        &format!("label:{chat}"),
        name.as_bytes(),
    )?))
}

fn read_label(chat: i64, b: Option<Vec<u8>>) -> Option<String> {
    let bytes = open(master().ok()?, &format!("label:{chat}"), &b?).ok()?;
    std::str::from_utf8(&bytes).ok().map(str::to_owned)
}

pub async fn handle(
    db: &SqlitePool,
    owner: i64,
    r: Value,
    reader: &mut tokio::io::BufReader<&mut tokio::net::UnixStream>,
    output: &mut Option<std::fs::File>,
) -> Result<Value> {
    let num = |key: &str| r[key].as_i64().ok_or(anyhow!("integer"));
    let text = |key: &str| r[key].as_str().ok_or(anyhow!("text"));
    let uid = num("user_id")?;
    let chat = num("chat").unwrap_or(0);
    let op = text("op")?;
    let root = uid == owner;
    if root && (op.starts_with("inbox_") || op == "cleanup_retry") {
        return crate::inbox::handle(db, owner, op, &r).await;
    }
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
        "pin_state" | "pin_set" | "pin_verify" | "pin_remove" | "lock"
    ) {
        return security::pin(db, uid, owner, op, &r).await;
    }
    if matches!(
        op,
        "list"
            | "erase"
            | "restore"
            | "grant"
            | "audit"
            | "rights"
            | "overview"
            | "destination"
            | "source"
            | "sources"
            | "label"
            | "candidates"
            | "uncertain"
            | "interactive"
            | "enable"
            | "history"
    ) && !security::access(db, uid).await?
    {
        return Ok(denied);
    }
    if matches!(op, "grant" | "source" | "consent" | "destination" | "retry") {
        query("INSERT INTO audit_events(action,actor) VALUES(?,?)")
            .bind(op)
            .bind(uid)
            .execute(db)
            .await?;
    }
    let offset = num("offset").unwrap_or(0).max(0);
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
            let (connected, destination, enabled): (bool, Option<i64>, bool) = query_as(
                "SELECT connection IS NOT NULL,destination,attested_at IS NOT NULL FROM config",
            )
            .fetch_one(db)
            .await?;
            let (count,pending,failed,uncertain):(i64,i64,i64,i64)=query_as("SELECT count(*),count(pending),count(CASE WHEN failures>1 THEN 1 END),(SELECT count(*) FROM parts WHERE state=1) FROM entries").fetch_one(db).await?;
            return Ok(if root {
                json!({"root":true,"enabled":enabled,"admin":true,"connected":connected,"destination":destination,"count":count,"pending":pending,"failed":failed,"uncertain":uncertain,"crypto":master().is_ok()})
            } else {
                json!({"admin":admin,"reader":query_scalar::<_,bool>("SELECT EXISTS(SELECT 1 FROM grants WHERE uid=?)").bind(uid).fetch_one(db).await?})
            });
        }
        "consent" if chat == uid && r["on"] == false => {
            let mut tx = db.begin().await?;
            query("UPDATE sources SET active=0,consent=0 WHERE chat=?")
                .bind(uid)
                .execute(&mut *tx)
                .await?;
            query("INSERT INTO withdrawals VALUES(?,unixepoch()) ON CONFLICT(chat) DO UPDATE SET created=unixepoch()").bind(uid).execute(&mut *tx).await?;
            tx.commit().await?;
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
            let on = r["on"] == true;
            if chat > 0 {
                let changed=query("UPDATE sources SET active=? WHERE chat=? AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?)")
                    .bind(on).bind(chat).bind(chat).execute(db).await?;
                if changed.rows_affected() != 1 {
                    return Ok(denied);
                }
            } else {
                let label = protect_label(chat, &r)?;
                query("INSERT INTO sources(chat,active,label) VALUES(?,?,?) ON CONFLICT(chat) DO UPDATE SET active=excluded.active,label=coalesce(excluded.label,label)").bind(chat).bind(on).bind(label).execute(db).await?;
            }
            return Ok(ok);
        }
        "interactive" => return Ok(ok),
        "list" | "history" => {
            let history = op == "history";
            let id = text("id").unwrap_or("");
            let event = text("event").unwrap_or("");
            let day = text("date").unwrap_or("");
            // Both the reference and each returned version must be visible to this user.
            let rows: Vec<ArchiveRow>=query_as(
                "SELECT id,chat,created,CASE WHEN deleted_at IS NOT NULL THEN 'deleted' ELSE event END,
                        pending IS NULL,author=?1,media,
                        (?2 OR EXISTS(SELECT 1 FROM grants WHERE uid=?1 AND chat=e.chat)),
                        mid, (SELECT count(*) FROM entries v WHERE v.origin=e.origin AND v.chat=e.chat AND v.mid=e.mid AND v.rowid<=e.rowid)
                 FROM entries e WHERE (?2 OR author=?1 OR EXISTS(SELECT 1 FROM grants WHERE uid=?1 AND chat=e.chat))
                 AND created>unixepoch()-86400*(SELECT retention_days FROM settings)
                 AND (?3=0 OR chat=?3)
                 AND (?4='' OR event=?4 OR (?4='deleted' AND deleted_at IS NOT NULL))
                 AND ((NOT ?5 AND (?6='' OR id=?6)) OR (?5 AND EXISTS(
                     SELECT 1 FROM entries v WHERE v.id=?6 AND v.origin=e.origin AND v.chat=e.chat AND v.mid=e.mid
                     AND (?2 OR v.author=?1 OR EXISTS(SELECT 1 FROM grants WHERE uid=?1 AND chat=v.chat)))))
                 AND (?7='' OR date(created,'unixepoch')=?7) AND (NOT ?8 OR media)
                 ORDER BY rowid DESC LIMIT 6 OFFSET ?9")
                .bind(uid).bind(root).bind(chat).bind(event).bind(history).bind(id)
                .bind(day).bind(r["media"]==true).bind(offset).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "erase" => {
            let deleted = query("DELETE FROM entries WHERE id=? AND (author=? OR ?)")
                .bind(text("id")?)
                .bind(uid)
                .bind(root)
                .execute(db)
                .await?;
            if deleted.rows_affected() != 1 {
                return Ok(denied);
            }
            query("INSERT INTO audit_events(action,actor) VALUES('erase',?)")
                .bind(uid)
                .execute(db)
                .await?;
            return Ok(ok);
        }
        "restore" => {
            let id = text("id")?.to_owned();
            let Some(wrapped)=query_scalar::<_,Vec<u8>>("SELECT wrapped FROM entries WHERE id=? AND pending IS NULL AND (? OR EXISTS(SELECT 1 FROM grants g WHERE g.uid=? AND g.chat=entries.chat))").bind(&id).bind(root).bind(uid).fetch_optional(db).await? else{return Ok(denied)};
            if !security::reserve_restore(db, uid).await? {
                return Ok(json!({"error":"limited"}));
            }
            let key = open(master()?, &id, &wrapped)?;
            let count: i64 = query_scalar("SELECT count(*) FROM parts WHERE entry=?")
                .bind(&id)
                .fetch_one(db)
                .await?;
            let name = id.clone();
            let pool = db.clone();
            let mut file = tokio::task::spawn_blocking(move || -> Result<std::fs::File> {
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
            // Decoding large archives can outlive a permission grant.
            let valid:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM entries WHERE id=? AND created>unixepoch()-86400*(SELECT retention_days FROM settings) AND (? OR EXISTS(SELECT 1 FROM grants g WHERE g.uid=? AND g.chat=entries.chat)))").bind(id).bind(root).bind(uid).fetch_one(db).await?;
            if !valid || !security::unlocked(db, uid).await? {
                return Ok(denied);
            }
            if r["stream"] == true {
                let size = file.metadata()?.len();
                *output = Some(file);
                return Ok(json!({"size":size}));
            }
            use std::io::{Read, Seek};
            file.rewind()?;
            let mut data = vec![];
            file.read_to_end(&mut data)?;
            return Ok(json!({"data":B64.encode(data)}));
        }
        _ if !root => return Ok(denied),
        _ => {}
    }
    match op {
        "enable" => {
            let mut tx = db.begin().await?;
            query("UPDATE config SET attested_at=unixepoch() WHERE attested_at IS NULL")
                .execute(&mut *tx)
                .await?;
            query("INSERT INTO audit_events(actor,action) VALUES(?,'attested')")
                .bind(uid)
                .execute(&mut *tx)
                .await?;
            tx.commit().await?;
        }
        "overview" => {
            let (total,active,size,media):(i64,i64,i64,i64)=query_as(
                "SELECT (SELECT count(*) FROM sources WHERE active AND timed=0 AND (chat<0 OR (SELECT attested_at FROM config) IS NOT NULL)
                    AND chat IS NOT (SELECT destination FROM config)),
                    (SELECT count(*) FROM pins),
                    (SELECT page_count FROM pragma_page_count)*(SELECT page_size FROM pragma_page_size),
                    (SELECT count(*) FROM entries WHERE media)").fetch_one(db).await?;
            return Ok(json!({"sources":total,"pins":active,"bytes":size,"media":media}));
        }
        "audit" => {
            let rows:Vec<(String,i64,i64)>=query_as("SELECT action,actor,created FROM audit_events ORDER BY rowid DESC LIMIT 9 OFFSET ?")
                .bind(offset).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "rights" => {
            let rows:Vec<(i64,i64)>=query_as("SELECT uid,0 FROM admins UNION ALL SELECT uid,chat FROM grants ORDER BY 1,2 LIMIT 7 OFFSET ?")
                .bind(offset).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "candidates" => {
            let rows: Vec<i64> = query_scalar(
                "SELECT chat FROM sources WHERE active AND chat>0 AND chat<>?1
                UNION SELECT uid FROM authors WHERE uid<>?1 ORDER BY 1 LIMIT 7 OFFSET ?2",
            )
            .bind(owner)
            .bind(offset)
            .fetch_all(db)
            .await?;
            return Ok(json!({"rows":rows}));
        }
        "timer" => {
            query("INSERT INTO sources(chat,active,timed) SELECT ?2,1,?1 WHERE ?2>0 AND (SELECT connection FROM config)=?3
                AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?2)
                ON CONFLICT(chat) DO UPDATE SET timed=excluded.timed").bind(r["on"]==true).bind(chat).bind(text("origin")?).execute(db).await?;
            query("UPDATE sources SET timed=? WHERE chat=? AND chat<0 AND ?=''")
                .bind(r["on"] == true)
                .bind(chat)
                .bind(text("origin")?)
                .execute(db)
                .await?;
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
        "discover" => {
            ensure!(chat > 0);
            let name = protect_label(chat, &r)?;
            query(
                "INSERT INTO sources(chat,label,active) SELECT ?1,?2,1 WHERE (SELECT connection FROM config)=?3
                AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?1)
                AND (SELECT attested_at FROM config) IS NOT NULL
                ON CONFLICT(chat) DO UPDATE SET label=coalesce(excluded.label,sources.label)",
            )
            .bind(chat)
            .bind(name)
            .bind(text("origin")?)
            .execute(db)
            .await?;
        }
        "label" => {
            let name: Option<Vec<u8>> = query_scalar("SELECT label FROM sources WHERE chat=?")
                .bind(chat)
                .fetch_optional(db)
                .await?
                .flatten();
            return Ok(json!({"label":read_label(chat,name)}));
        }
        "sources" => {
            type Source = (i64, bool, bool, bool, Option<Vec<u8>>, bool);
            let rows: Vec<Source> = query_as("SELECT chat,active,consent,timed,label,EXISTS(SELECT 1 FROM withdrawals w WHERE w.chat=s.chat)
                FROM sources s WHERE chat IS NOT (SELECT destination FROM config) ORDER BY active DESC,chat LIMIT 7 OFFSET ?")
                .bind(offset).fetch_all(db).await?;
            let result: Vec<_> = rows
                .into_iter()
                .map(|(id, active, consent, timed, label, withdrawn)| {
                    json!([id, active, consent, timed, read_label(id, label), withdrawn])
                })
                .collect();
            return Ok(json!({"rows":result}));
        }
        "grant" => {
            let user = num("target")?;
            ensure!(user > 0 && user != owner);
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
                let wrapped = seal(master()?, &id, &key[..])?;
                let mut tx = db.begin().await?;
                let added=query("INSERT INTO entries(id,chat,mid,author,revision,origin,wrapped,pending,media) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(origin,chat,mid,revision) DO NOTHING").bind(&id).bind(chat).bind(mid).bind(author).bind(num("revision")?).bind(origin).bind(wrapped).bind(pending).bind(r["media"]==true).execute(&mut *tx).await?.rows_affected();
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
        }
        "next" => {
            let row:Option<(String,i64,i64,Vec<u8>,i64,bool)>=query_as("SELECT entry,n,destination,pgn,created,graphics FROM parts p JOIN entries e ON p.entry=e.id CROSS JOIN config CROSS JOIN settings WHERE state=0 AND e.pending IS NULL AND created>unixepoch()-86400*retention_days AND event IS NOT NULL AND destination IS NOT NULL ORDER BY p.rowid LIMIT 1").fetch_optional(db).await?;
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
            let rows: Vec<(i64, i64)> = query_as(
                "SELECT dest,sent FROM cleanup LEFT JOIN cleanup_retry USING(dest,sent)
                 WHERE due IS NULL OR due<=unixepoch() ORDER BY coalesce(due,0),dest,sent LIMIT 10",
            )
            .fetch_all(db)
            .await?;
            return Ok(json!({"rows":rows}));
        }
        "defer_cleanup" => {
            let first: bool = query_scalar(
                "SELECT NOT EXISTS(SELECT 1 FROM cleanup_retry WHERE dest=? AND sent=?)",
            )
            .bind(chat)
            .bind(num("mid")?)
            .fetch_one(db)
            .await?;
            query(
                "INSERT OR REPLACE INTO cleanup_retry(dest,sent,due)
                 SELECT dest,sent,unixepoch()+? FROM cleanup WHERE dest=? AND sent=?",
            )
            .bind(if first { 300 } else { 86400 })
            .bind(chat)
            .bind(num("mid")?)
            .execute(db)
            .await?;
            return Ok(json!({"first":first}));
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
