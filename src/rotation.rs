// Operate only on a disposable working copy made from a verified snapshot.
use crate::crypto::{open, seal};
use anyhow::{Result, ensure};
use sqlx::{
    Connection, SqliteConnection, query, query_as, query_scalar, sqlite::SqliteConnectOptions,
};
use std::{env, fs, path::Path};
use zeroize::Zeroizing;

pub async fn rotate(owner: u64, work: &Path, new_file: &Path, source_hash: &str) -> Result<()> {
    let old = Zeroizing::new(fs::read(env::var("NETSOR_MASTER_KEY_FILE")?)?);
    let new = Zeroizing::new(fs::read(new_file)?);
    ensure!(old.len() == 32 && new.len() == 32 && new != old);
    ensure!(work.file_name().is_some_and(|s| s == "rotation.partial") && !work.is_symlink());
    let mut db =
        SqliteConnection::connect_with(&SqliteConnectOptions::new().filename(work)).await?;
    let verifier: Vec<u8> = query_scalar("SELECT verifier FROM config WHERE owner=?")
        .bind(owner as i64)
        .fetch_one(&mut db)
        .await?;
    let context = owner.to_string();
    let done = open(&new, &context, &verifier).is_ok();
    if !done {
        ensure!(&open(&old, &context, &verifier)?[..] == b"NETSOR");
        let mut tx = db.begin().await?;
        query("CREATE TABLE IF NOT EXISTS rotation_checkpoint(id INTEGER PRIMARY KEY,proof BLOB NOT NULL)").execute(&mut *tx).await?;
        let proof = seal(&new, source_hash, b"rotation")?;
        query("INSERT OR IGNORE INTO rotation_checkpoint VALUES(1,?)")
            .bind(proof)
            .execute(&mut *tx)
            .await?;
        let proof: Vec<u8> = query_scalar("SELECT proof FROM rotation_checkpoint WHERE id=1")
            .fetch_one(&mut *tx)
            .await?;
        ensure!(&open(&new, source_hash, &proof)?[..] == b"rotation");
        tx.commit().await?;
    }
    for (table, column, domain) in [
        ("entries", "wrapped", "id"),
        ("block_keys", "wrapped", "'blocks:'||chat"),
        ("sources", "label", "'label:'||chat"),
        ("pins", "verifier", "'netsor:pin:'||uid"),
        ("inbox", "payload", "'update:'||uid"),
    ] {
        if table == "block_keys"
            && !query_scalar::<_, bool>(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE name='block_keys')",
            )
            .fetch_one(&mut db)
            .await?
        {
            continue;
        }
        let read = format!(
            "SELECT rowid, {domain}, {column} FROM {table} WHERE {column} IS NOT NULL AND (?1 IS NULL OR rowid>?1) ORDER BY rowid LIMIT 32"
        );
        let write = format!("UPDATE {table} SET {column}=? WHERE rowid=?");
        let mut cursor: Option<i64> = None;
        loop {
            let mut tx = db.begin().await?;
            let rows: Vec<(i64, String, Vec<u8>)> =
                query_as(&read).bind(cursor).fetch_all(&mut *tx).await?;
            if rows.is_empty() {
                tx.commit().await?;
                break;
            }
            for (row, domain, blob) in rows {
                cursor = Some(row);
                if open(&new, &domain, &blob).is_ok() {
                    continue;
                }
                ensure!(!done);
                let clear = open(&old, &domain, &blob)?;
                let replaced = seal(&new, &domain, &clear)?;
                ensure!(open(&new, &domain, &replaced)? == clear);
                query(&write)
                    .bind(replaced)
                    .bind(row)
                    .execute(&mut *tx)
                    .await?;
            }
            tx.commit().await?;
        }
    }
    if !done {
        let mut tx = db.begin().await?;
        query("UPDATE config SET verifier=?")
            .bind(seal(&new, &context, b"NETSOR")?)
            .execute(&mut *tx)
            .await?;
        query("DROP TABLE rotation_checkpoint")
            .execute(&mut *tx)
            .await?;
        tx.commit().await?;
    }
    ensure!(
        query_scalar::<_, String>("PRAGMA integrity_check")
            .fetch_one(&mut db)
            .await?
            == "ok"
    );
    db.close().await?;
    Ok(())
}
