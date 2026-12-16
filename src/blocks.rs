// Optional equality sharing for pending media blocks within a single chat.
use crate::crypto::{master, open, random, seal};
use anyhow::{Result, ensure};
use hmac::{Hmac, Mac};
use sha2::Sha256;
use sqlx::{Sqlite, SqlitePool, Transaction, query, query_as, query_scalar};
use zeroize::Zeroizing;

pub async fn store(
    tx: &mut Transaction<'_, Sqlite>,
    id: &str,
    n: i64,
    chat: i64,
    data: &[u8],
) -> Result<()> {
    let domain = format!("blocks:{chat}");
    let wrapped: Option<Vec<u8>> = query_scalar("SELECT wrapped FROM block_keys WHERE chat=?")
        .bind(chat)
        .fetch_optional(&mut **tx)
        .await?;
    let key = if let Some(blob) = wrapped {
        open(master()?, &domain, &blob)?
    } else {
        let key = Zeroizing::new(random::<64>().to_vec());
        query("INSERT INTO block_keys VALUES(?,?)")
            .bind(chat)
            .bind(seal(master()?, &domain, &key)?)
            .execute(&mut **tx)
            .await?;
        key
    };
    ensure!(key.len() == 64);
    let mut mac = Hmac::<Sha256>::new_from_slice(&key[32..])?;
    mac.update(b"netsor:block:v1");
    mac.update(data);
    let token = hex::encode(mac.finalize().into_bytes());
    if !query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM blocks WHERE chat=? AND token=?)")
        .bind(chat)
        .bind(&token)
        .fetch_one(&mut **tx)
        .await?
    {
        query("INSERT INTO blocks VALUES(?,?,?)")
            .bind(chat)
            .bind(&token)
            .bind(seal(&key[..32], &format!("block:{chat}:{token}"), data)?)
            .execute(&mut **tx)
            .await?;
    }
    query("INSERT INTO chunks VALUES(?,?,x'')")
        .bind(id)
        .bind(n)
        .execute(&mut **tx)
        .await?;
    query("INSERT INTO block_refs VALUES(?,?,?,?)")
        .bind(id)
        .bind(n)
        .bind(chat)
        .bind(token)
        .execute(&mut **tx)
        .await?;
    Ok(())
}

pub async fn load(db: &SqlitePool, id: &str, key: &[u8], n: usize) -> Result<Zeroizing<Vec<u8>>> {
    let chunk: Vec<u8> = query_scalar("SELECT payload FROM chunks WHERE entry=? AND n=?")
        .bind(id)
        .bind(n as i64)
        .fetch_one(db)
        .await?;
    if !chunk.is_empty() {
        return open(key, &format!("chunk:{id}:{n}"), &chunk);
    }
    let (chat,token,wrapped,data):(i64,String,Vec<u8>,Vec<u8>)=query_as(
        "SELECT r.chat,r.token,k.wrapped,b.data FROM block_refs r JOIN blocks b USING(chat,token)
        JOIN block_keys k USING(chat) JOIN entries e ON e.id=r.entry AND e.chat=r.chat WHERE r.entry=? AND r.n=?")
        .bind(id).bind(n as i64).fetch_one(db).await?;
    let block_key = open(master()?, &format!("blocks:{chat}"), &wrapped)?;
    ensure!(block_key.len() == 64);
    let clear = open(&block_key[..32], &format!("block:{chat}:{token}"), &data)?;
    ensure!(!clear.is_empty());
    Ok(clear)
}
