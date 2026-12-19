use crate::{crypto::*, security};
use anyhow::{Result, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::{SqlitePool, query, query_as, query_scalar};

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

// Borrow metadata from the validated frame. Do not copy attachment payloads.
#[derive(Deserialize)]
struct Fields<'a> {
    user_id: i64,
    op: &'a str,
    #[serde(default)]
    chat: i64,
    #[serde(default)]
    offset: i64,
    #[serde(default)]
    id: &'a str,
    #[serde(default)]
    event: &'a str,
    #[serde(default)]
    date: &'a str,
    #[serde(default)]
    code: &'a str,
    #[serde(default)]
    media: bool,
    #[serde(default)]
    favorite: bool,
    #[serde(default)]
    stream: bool,
    #[serde(default)]
    dialogs: bool,
    on: Option<bool>,
    lang: Option<&'a str>,
    origin: Option<&'a str>,
    label: Option<&'a str>,
}

fn protect_label(chat: i64, label: Option<&str>) -> Result<Option<Vec<u8>>> {
    let Some(name) = label else {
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
    let Ok(fields) = Fields::deserialize(&r) else {
        return Ok(json!({"error":"invalid"}));
    };
    let Fields {
        user_id: uid,
        chat,
        op,
        offset,
        ..
    } = fields;
    let root = uid == owner;
    if op.starts_with("inbox_") || op == "cleanup_retry" {
        if !root {
            return Ok(json!({"error":"denied"}));
        }
        let Ok(command) = crate::inbox::Command::deserialize(&r) else {
            return Ok(json!({"error":"invalid"}));
        };
        return crate::inbox::handle(db, owner, command).await;
    }
    let admin = crate::permissions::admin(db, uid, root).await?;
    let denied = json!({"error":"denied"});
    let ok = json!({"ok":true});
    if uid <= 0 {
        return Ok(denied);
    }
    if matches!(
        op,
        "pin_state" | "pin_set" | "pin_verify" | "pin_remove" | "lock"
    ) {
        return security::pin(db, uid, owner, op, fields.code).await;
    }
    if !crate::permissions::allowed(db, uid, op).await? {
        return Ok(denied);
    }
    if matches!(
        op,
        "grant" | "source" | "consent" | "destination" | "retry" | "retry_render"
    ) {
        query("INSERT INTO audit_events(action,actor) VALUES(?,?)")
            .bind(op)
            .bind(uid)
            .execute(db)
            .await?;
    }
    match op {
        "language" => {
            if let Some(lang) = fields.lang {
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
            let (count,pending,failed,uncertain):(i64,i64,i64,i64)=query_as("SELECT count(*),count(pending),count(CASE WHEN failures>1 THEN 1 END),(SELECT count(*) FROM parts WHERE state=3 OR (state=1 AND active_until<=unixepoch())) FROM live_entries WHERE event IS NOT NULL").fetch_one(db).await?;
            return Ok(if root {
                json!({"root":true,"enabled":enabled,"admin":true,"connected":connected,"destination":destination,"count":count,"pending":pending,"failed":failed,"uncertain":uncertain,"crypto":master().is_ok()})
            } else {
                json!({"admin":admin,"reader":query_scalar::<_,bool>("SELECT EXISTS(SELECT 1 FROM readers WHERE uid=?)").bind(uid).fetch_one(db).await?})
            });
        }
        "consent" if chat == uid && fields.on == Some(false) => {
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
            let sql = if fields.on == Some(true) {
                "INSERT OR IGNORE INTO authors(chat,uid) VALUES(?,?)"
            } else {
                "DELETE FROM authors WHERE chat=? AND uid=?"
            };
            query(sql).bind(chat).bind(uid).execute(db).await?;
            return Ok(ok);
        }
        "source" if root || (admin && chat < 0) => {
            ensure!(chat != 0);
            let on = fields.on == Some(true);
            if chat > 0 {
                let changed=query("UPDATE sources SET active=? WHERE chat=? AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?)")
                    .bind(on).bind(chat).bind(chat).execute(db).await?;
                if changed.rows_affected() != 1 {
                    return Ok(denied);
                }
            } else {
                let label = protect_label(chat, fields.label)?;
                query("INSERT INTO sources(chat,active,label) VALUES(?,?,?) ON CONFLICT(chat) DO UPDATE SET active=excluded.active,label=coalesce(excluded.label,label)").bind(chat).bind(on).bind(label).execute(db).await?;
            }
            return Ok(ok);
        }
        "mark" | "search" => {
            let Ok(command) = crate::catalog::Command::deserialize(&r) else {
                return Ok(json!({"error":"invalid"}));
            };
            return crate::catalog::handle(db, uid, root, command).await;
        }
        "interactive" => return Ok(ok),
        "list" | "history" => {
            let history = op == "history";
            let id = fields.id;
            let event = fields.event;
            let day = fields.date;
            // Both the reference and each returned version must be visible to this user.
            let rows: Vec<ArchiveRow>=query_as(
                "SELECT id,chat,created,CASE WHEN deleted_at IS NOT NULL THEN 'deleted' ELSE event END,
                        pending IS NULL,author=?1,media,
                        (?2 OR EXISTS(SELECT 1 FROM readers WHERE uid=?1 AND chat=e.chat)),
                        mid, (SELECT count(*) FROM live_entries v WHERE v.origin=e.origin AND v.chat=e.chat AND v.mid=e.mid AND v.rowid<=e.rowid)
                 FROM live_entries e WHERE event IS NOT NULL AND (?2 OR author=?1 OR EXISTS(SELECT 1 FROM readers WHERE uid=?1 AND chat=e.chat))

                 AND (NOT ?10 OR EXISTS(SELECT 1 FROM marks m WHERE m.entry=e.id AND m.uid=?1 AND m.favorite))
                 AND (?3=0 OR chat=?3)
                 AND (?4='' OR event=?4 OR (?4='deleted' AND deleted_at IS NOT NULL))
                 AND ((NOT ?5 AND (?6='' OR id=?6)) OR (?5 AND EXISTS(
                     SELECT 1 FROM live_entries v WHERE v.id=?6 AND v.origin=e.origin AND v.chat=e.chat AND v.mid=e.mid
                     AND (?2 OR v.author=?1 OR EXISTS(SELECT 1 FROM readers WHERE uid=?1 AND chat=v.chat)))))
                 AND (?7='' OR date(created,'unixepoch')=?7) AND (NOT ?8 OR media)
                 ORDER BY rowid DESC LIMIT 6 OFFSET ?9")
                .bind(uid).bind(root).bind(chat).bind(event).bind(history).bind(id)
                .bind(day).bind(fields.media).bind(offset).bind(fields.favorite).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "erase_mine" => {
            let mut tx = db.begin_with("BEGIN IMMEDIATE").await?;
            let removed = query("DELETE FROM entries WHERE author=?")
                .bind(uid)
                .execute(&mut *tx)
                .await?
                .rows_affected();
            query("DELETE FROM marks WHERE uid=?")
                .bind(uid)
                .execute(&mut *tx)
                .await?;
            query("INSERT INTO audit_events(action,actor) VALUES('erase_mine',?)")
                .bind(uid)
                .execute(&mut *tx)
                .await?;
            tx.commit().await?;
            return Ok(json!({"removed":removed}));
        }
        "erase" => {
            let deleted = query("DELETE FROM entries WHERE id=? AND (author=? OR ?)")
                .bind(fields.id)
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
            let id = fields.id.to_owned();
            let Some(wrapped)=query_scalar::<_,Vec<u8>>("SELECT wrapped FROM live_entries WHERE id=? AND event IS NOT NULL AND pending IS NULL AND (? OR EXISTS(SELECT 1 FROM readers g WHERE g.uid=? AND g.chat=live_entries.chat))").bind(&id).bind(root).bind(uid).fetch_optional(db).await? else{return Ok(denied)};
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
            let valid:bool=query_scalar("SELECT EXISTS(SELECT 1 FROM live_entries WHERE id=? AND (? OR EXISTS(SELECT 1 FROM readers g WHERE g.uid=? AND g.chat=live_entries.chat)))").bind(id).bind(root).bind(uid).fetch_one(db).await?;
            if !valid || !security::unlocked(db, uid).await? {
                return Ok(denied);
            }
            if fields.stream {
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
        "dialog" => {
            let Ok(command) = crate::dialog::Command::deserialize(&r) else {
                return Ok(json!({"error":"invalid"}));
            };
            return crate::dialog::handle(db, uid, command, output).await;
        }
        "overview" if fields.dialogs => {
            type Summary = (i64, Option<Vec<u8>>, i64, i64, bool, Option<i64>);
            let rows: Vec<Summary> = query_as(
                "SELECT e.chat,s.label,count(*),max(e.created),max(e.media),s.days
                 FROM live_entries e LEFT JOIN sources s ON s.chat=e.chat
                 WHERE e.dialog
                 AND (?1=0 OR e.chat=?1)
                 GROUP BY e.chat ORDER BY max(e.created) DESC,e.chat LIMIT 7 OFFSET ?2",
            )
            .bind(chat)
            .bind(offset)
            .fetch_all(db)
            .await?;
            let rows:Vec<_>=rows.into_iter().map(|(chat,label,count,last,media,days)|{
                json!({"chat":chat,"label":read_label(chat,label),"count":count,"last":last,"media":media,"days":days})
            }).collect();
            return Ok(json!({"rows":rows}));
        }
        "overview" => {
            let (total,active,size,media):(i64,i64,i64,i64)=query_as(
                "SELECT (SELECT count(*) FROM sources WHERE active AND timed=0 AND (chat<0 OR (SELECT attested_at FROM config) IS NOT NULL)
                    AND chat IS NOT (SELECT destination FROM config)),
                    (SELECT count(*) FROM pins),
                    (SELECT page_count FROM pragma_page_count)*(SELECT page_size FROM pragma_page_size),
                    (SELECT count(*) FROM live_entries WHERE event IS NOT NULL AND media)").fetch_one(db).await?;
            return Ok(json!({"sources":total,"pins":active,"bytes":size,"media":media}));
        }
        "audit" => {
            let rows:Vec<(String,i64,i64)>=query_as("SELECT action,actor,created FROM audit_events ORDER BY rowid DESC LIMIT 9 OFFSET ?")
                .bind(offset).fetch_all(db).await?;
            return Ok(json!({"rows":rows}));
        }
        "rights" => {
            let rows:Vec<(i64,i64)>=query_as("SELECT uid,0 FROM admins UNION ALL SELECT uid,chat FROM readers ORDER BY 1,2 LIMIT 7 OFFSET ?")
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
            query("INSERT INTO sources(chat,active,timed) SELECT ?2,(SELECT NOT opt_in FROM settings),?1 WHERE ?2>0 AND (SELECT connection FROM config)=?3
                AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?2)
                ON CONFLICT(chat) DO UPDATE SET timed=excluded.timed").bind(fields.on == Some(true)).bind(chat).bind(fields.origin).execute(db).await?;
            query("UPDATE sources SET timed=? WHERE chat=? AND chat<0 AND ?=''")
                .bind(fields.on == Some(true))
                .bind(chat)
                .bind(fields.origin)
                .execute(db)
                .await?;
        }
        "connect" => {
            query("UPDATE config SET connection=?")
                .bind(fields.origin)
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
            let name = protect_label(chat, fields.label)?;
            query(
                "INSERT INTO sources(chat,label,active) SELECT ?1,?2,(SELECT NOT opt_in FROM settings) WHERE (SELECT connection FROM config)=?3
                AND NOT EXISTS(SELECT 1 FROM withdrawals WHERE chat=?1)
                AND (SELECT attested_at FROM config) IS NOT NULL
                ON CONFLICT(chat) DO UPDATE SET label=coalesce(excluded.label,sources.label)",
            )
            .bind(chat)
            .bind(name)
            .bind(fields.origin)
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
            type Source = (i64, bool, bool, bool, Option<Vec<u8>>, bool, Option<i64>);
            let rows: Vec<Source> = query_as("SELECT chat,active,consent,timed,label,EXISTS(SELECT 1 FROM withdrawals w WHERE w.chat=s.chat),days
                FROM sources s WHERE chat IS NOT (SELECT destination FROM config) ORDER BY active DESC,chat LIMIT 7 OFFSET ?")
                .bind(offset).fetch_all(db).await?;
            let result: Vec<_> = rows
                .into_iter()
                .map(|(id, active, consent, timed, label, withdrawn, days)| {
                    json!([
                        id,
                        active,
                        consent,
                        timed,
                        read_label(id, label),
                        withdrawn,
                        days
                    ])
                })
                .collect();
            return Ok(json!({"rows":result}));
        }
        "grant" | "chat_days" => {
            let Ok(change) = crate::permissions::Change::deserialize(&r) else {
                return Ok(json!({"error":"invalid"}));
            };
            return crate::permissions::apply(db, owner, change).await;
        }
        "alarm" => {
            let status = crate::health::report(db).await?;
            let attention = status["blocked"] == true
                || status["pressure"] == true
                || status["stalled"] == true
                || status["codec"] == false;
            return Ok(json!({"attention":attention}));
        }
        "metrics" => return crate::health::report(db).await,
        "check" | "save" | "deleted" => {
            let Ok(command) = crate::storage::Command::deserialize(&r) else {
                return Ok(json!({"error":"invalid"}));
            };
            return crate::storage::handle(db, command, reader).await;
        }
        _ => {
            let Ok(command) = crate::jobs::Command::deserialize(&r) else {
                return Ok(json!({"error":"invalid"}));
            };
            return crate::jobs::handle(db, command).await;
        }
    }
    Ok(ok)
}
