use aes_gcm::{
    Aes256Gcm, KeyInit, Nonce,
    aead::{Aead, Payload},
};
use anyhow::{Result, anyhow, ensure};
use rand::{RngCore, rngs::OsRng};
use sha2::{Digest, Sha256};
use sqlx::SqlitePool;
use std::{
    env, fs,
    process::{Command, Stdio},
    sync::OnceLock,
};
use zeroize::Zeroizing;
pub static MASTER: OnceLock<Zeroizing<Vec<u8>>> = OnceLock::new();
pub fn random<const N: usize>() -> [u8; N] {
    let mut b = [0; N];
    OsRng.fill_bytes(&mut b);
    b
}
pub fn seal(key: &[u8], id: &str, data: &[u8]) -> Result<Vec<u8>> {
    let nonce = random::<12>();
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|_| anyhow!("key"))?;
    let tag = cipher
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: data,
                aad: id.as_bytes(),
            },
        )
        .map_err(|_| anyhow!("seal"))?;
    Ok([nonce.as_slice(), &tag].concat())
}
pub fn open(key: &[u8], id: &str, data: &[u8]) -> Result<Zeroizing<Vec<u8>>> {
    ensure!(data.len() >= 28);
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|_| anyhow!("key"))?;
    Ok(Zeroizing::new(
        cipher
            .decrypt(
                Nonce::from_slice(&data[..12]),
                Payload {
                    msg: &data[12..],
                    aad: id.as_bytes(),
                },
            )
            .map_err(|_| anyhow!("auth"))?,
    ))
}
pub fn master() -> Result<&'static [u8]> {
    Ok(MASTER.get().ok_or(anyhow!("disabled"))?)
}
pub async fn init(pool: &SqlitePool, owner: u64) -> Result<()> {
    let Ok(path) = env::var("NETSOR_MASTER_KEY_FILE")
        .map(std::path::PathBuf::from)
        .or_else(|_| {
            env::var("CREDENTIALS_DIRECTORY").map(|d| std::path::PathBuf::from(d).join("master"))
        })
    else {
        return Ok(());
    };
    let key = Zeroizing::new(fs::read(path)?);
    ensure!(key.len() == 32);
    let bin = env::var("NETSOR_SHACHOFEN_BIN")?;
    ensure!(
        std::path::Path::new(&bin).is_absolute()
            && Command::new(bin)
                .arg("--version")
                .output()?
                .stdout
                .windows(15)
                .any(|s| s == b"experimental v2")
    );
    let verifier = seal(&key, &owner.to_string(), b"NETSOR")?;
    sqlx::query("UPDATE config SET verifier=?,owner=? WHERE verifier IS NULL")
        .bind(verifier)
        .bind(owner as i64)
        .execute(pool)
        .await?;
    let saved: Vec<u8> = sqlx::query_scalar("SELECT verifier FROM config")
        .fetch_one(pool)
        .await?;
    open(&key, &owner.to_string(), &saved)?;
    MASTER.set(key).ok();
    Ok(())
}
fn convert(key: &[u8], data: &[u8], encode: bool) -> Result<Vec<u8>> {
    let dir = tempfile::Builder::new()
        .prefix("codec-")
        .tempdir_in(env::var("NETSOR_RUNTIME_DIR")?)?;
    let root = dir.path().canonicalize()?;
    fs::write(root.join("key"), key)?;
    fs::write(root.join("in"), data)?;
    let mut cmd = Command::new("/usr/bin/timeout");
    cmd.current_dir(&root)
        .env_clear()
        .env("TMPDIR", &root)
        .env("PATH", "/usr/bin:/bin")
        .args(["-k", "5", "600"])
        .arg(env::var("NETSOR_SHACHOFEN_BIN")?)
        .arg(if encode { "encode" } else { "decode" })
        .args(["--format", "v2", "--key-file", "key"]);
    if encode {
        cmd.args(["--ecc", "0"]);
    }
    ensure!(
        cmd.args(["in", "out"])
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .stdout(Stdio::null())
            .status()?
            .success()
    );
    ensure!(fs::metadata(root.join("out"))?.len() < 49_000_000);
    Ok(fs::read(root.join("out"))?)
}
#[cfg(not(test))]
const PART: usize = 3 * 1024 * 1024;
#[cfg(test)]
const PART: usize = 128;
fn encode(id: &str, key: &[u8], bytes: &[u8]) -> Result<Vec<Vec<u8>>> {
    let hash = hex::encode(Sha256::digest(bytes));
    let mut parts = vec![];
    for (n, data) in bytes.chunks(PART).enumerate() {
        let mut input =
            format!("NETSOR1 {id} {n} {} {hash}\n", bytes.len().div_ceil(PART)).into_bytes();
        input.extend_from_slice(data);
        let pgn = convert(key, &input, true)?;
        ensure!(convert(key, &pgn, false)? == input);
        parts.push(pgn);
    }
    Ok(parts)
}
pub fn decode(id: &str, key: &[u8], parts: Vec<Vec<u8>>) -> Result<Vec<u8>> {
    let mut bytes = vec![];
    let mut hash = String::new();
    let count = parts.len();
    for (n, pgn) in parts.iter().enumerate() {
        let plain = convert(key, pgn, false)?;
        let end = plain
            .iter()
            .position(|b| *b == 10)
            .ok_or(anyhow!("header"))?;
        let header = std::str::from_utf8(&plain[..end])?;
        let digest = header
            .strip_prefix(&format!("NETSOR1 {id} {n} {count} "))
            .ok_or(anyhow!("order"))?;
        if n == 0 {
            hash = digest.into();
        }
        ensure!(hash == digest);
        bytes.extend_from_slice(&plain[end + 1..]);
    }
    ensure!(hash == hex::encode(Sha256::digest(&bytes)));
    Ok(bytes)
}
async fn step(pool: &SqlitePool) -> Result<bool> {
    sqlx::query("DELETE FROM audit_events WHERE created<=unixepoch()-86400*(SELECT retention_days FROM settings)").execute(pool).await?;
    sqlx::query("DELETE FROM entries WHERE (dialog=0 AND deleted_at IS NULL AND created<=unixepoch()-86400) OR created<=unixepoch()-86400*(SELECT retention_days FROM settings)").execute(pool).await?;
    let Some((id,wrapped,pending))=sqlx::query_as::<_,(String,Vec<u8>,Vec<u8>)>("SELECT id,wrapped,pending FROM entries WHERE pending IS NOT NULL AND deleted_at IS NOT NULL AND retry<=unixepoch() ORDER BY rowid LIMIT 1").fetch_optional(pool).await? else{return Ok(false)};
    sqlx::query("UPDATE entries SET retry=unixepoch()+min(3600,10*(1<<min(9,failures))),failures=failures+1 WHERE id=?").bind(&id).execute(pool).await?;
    let name = id.clone();
    let parts = tokio::task::spawn_blocking(move || {
        let key = open(master()?, &name, &wrapped)?;
        encode(&name, &key, &open(&key, &name, &pending)?)
    })
    .await??;
    let mut tx = pool.begin().await?;
    sqlx::query("UPDATE entries SET pending=NULL,failures=0 WHERE id=?")
        .bind(&id)
        .execute(&mut *tx)
        .await?;
    for (n, pgn) in parts.into_iter().enumerate() {
        sqlx::query("INSERT INTO parts(entry,n,pgn) VALUES(?,?,?)")
            .bind(&id)
            .bind(n as i64)
            .bind(pgn)
            .execute(&mut *tx)
            .await?;
    }
    if sqlx::query_scalar::<_, bool>(
        "SELECT EXISTS(SELECT 1 FROM over_quota WHERE chat=(SELECT chat FROM entries WHERE id=?))",
    )
    .bind(&id)
    .fetch_one(&mut *tx)
    .await?
    {
        tx.rollback().await?;
        sqlx::query(
            "UPDATE entries SET retry=unixepoch()+3600,failures=max(2,failures) WHERE id=?",
        )
        .bind(&id)
        .execute(pool)
        .await?;
    } else {
        tx.commit().await?;
    }
    Ok(true)
}
pub async fn worker(pool: SqlitePool) {
    loop {
        match step(&pool).await {
            Ok(true) => continue,
            Err(_) => eprintln!("Archive job failed; retry scheduled"),
            _ => {}
        }
        tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wrong_key_and_record_id_are_rejected() {
        let a = random::<32>();
        let sealed = seal(&a, "record", b"data").unwrap();
        assert!(open(&a, "other", &sealed).is_err());
        assert!(open(&random::<32>(), "record", &sealed).is_err());
        assert_eq!(open(&a, "record", &sealed).unwrap().as_slice(), b"data");
    }

    #[test]
    #[ignore = "requires the pinned CLI and private runtime directory"]
    fn pgn_parts() {
        let key = random::<32>();
        let input = random::<300>();
        let mut parts = encode("test", &key, &input).unwrap();
        assert_eq!(parts.len(), 3);
        assert_eq!(decode("test", &key, parts.clone()).unwrap(), input);
        assert!(decode("test", &random::<32>(), parts.clone()).is_err());
        parts.swap(0, 1);
        assert!(decode("test", &key, parts).is_err());
    }
}
