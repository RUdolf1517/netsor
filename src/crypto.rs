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
    ensure!(
        helper_ready()
            && Command::new(helper()?)
                .arg("--version")
                .output()
                .is_ok_and(|out| out.status.success() && out.stdout == b"netsor-v2 1\n"),
        "netsor-v2 missing, incompatible or not executable beside shachofen"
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
#[derive(Clone, Copy, Default)]
pub struct Profile {
    pub ecc: u8,
    pub compressed: bool,
}
impl Profile {
    pub fn configured() -> Result<Self> {
        let ecc = env::var("NETSOR_ECC").unwrap_or("0".into()).parse()?;
        let compress = env::var("NETSOR_COMPRESS").unwrap_or("0".into());
        ensure!(ecc <= 8 && matches!(compress.as_str(), "0" | "1"));
        Ok(Self {
            ecc,
            compressed: compress == "1",
        })
    }
}
// The engine owns this namespace only after binding the private IPC socket.
// Offline recovery uses its own temporary directories, even if run concurrently.
static ENGINE_SCRATCH: OnceLock<std::path::PathBuf> = OnceLock::new();

pub fn init_scratch(runtime: &std::path::Path) -> Result<()> {
    use std::os::unix::fs::DirBuilderExt;
    let root = runtime.join("engine-scratch");
    if !root.try_exists()? {
        fs::DirBuilder::new().mode(0o700).create(&root)?;
    }
    ensure!(fs::symlink_metadata(&root)?.is_dir());
    for entry in fs::read_dir(&root)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() && entry.file_name().to_string_lossy().starts_with("codec-")
        {
            fs::remove_dir_all(entry.path())?;
        }
    }
    ENGINE_SCRATCH
        .set(root)
        .map_err(|_| anyhow!("duplicate scratch initialization"))
}

fn helper() -> Result<std::path::PathBuf> {
    Ok(std::path::PathBuf::from(env::var("NETSOR_SHACHOFEN_BIN")?).with_file_name("netsor-v2"))
}

pub fn helper_ready() -> bool {
    use rustix::fs::{Access, access};
    helper().is_ok_and(|path| path.is_file() && access(path, Access::EXEC_OK).is_ok())
}

pub fn compact() -> bool {
    env::var("NETSOR_COMPACT").as_deref() != Ok("0")
}

pub fn render(data: Vec<u8>) -> Result<Vec<u8>> {
    if !data.starts_with(b"NSV2\0") {
        ensure!(data.starts_with(b"[Shachofen "));
        let packed = pack(&data)?;
        ensure!(packed.starts_with(b"NSV2\0"));
        return Ok(data);
    }
    let pgn = invoke(&[], &data, None, Some("render"))?;
    ensure!(pgn.starts_with(b"[Shachofen ") && pack(&pgn)? == data);
    Ok(pgn)
}

pub fn pack(pgn: &[u8]) -> Result<Vec<u8>> {
    invoke(&[], pgn, None, Some("pack"))
}

fn convert(key: &[u8], data: &[u8], profile: Option<Profile>) -> Result<Vec<u8>> {
    let action = match profile {
        Some(_) if compact() => Some("seal"),
        None if data.starts_with(b"NSV2\0") => Some("open"),
        _ => None,
    };
    invoke(key, data, profile, action)
}

fn invoke(
    key: &[u8],
    data: &[u8],
    profile: Option<Profile>,
    action: Option<&str>,
) -> Result<Vec<u8>> {
    let runtime = std::path::PathBuf::from(env::var("NETSOR_RUNTIME_DIR")?);
    let dir = tempfile::Builder::new()
        .prefix("codec-")
        .tempdir_in(ENGINE_SCRATCH.get().unwrap_or(&runtime))?;
    let root = dir.path().canonicalize()?;
    fs::write(root.join("key"), key)?;
    fs::write(root.join("in"), data)?;
    let mut cmd = Command::new("/usr/bin/timeout");
    cmd.current_dir(&root)
        .env_clear()
        .env("TMPDIR", &root)
        .env("PATH", "/usr/bin:/bin")
        .args(["-k", "5", "600"]);
    if let Some(action) = action {
        cmd.arg(helper()?).arg(action);
        if let Some(profile) = profile {
            cmd.arg(profile.ecc.to_string())
                .arg(if profile.compressed { "1" } else { "0" });
        }
    } else {
        cmd.arg(env::var("NETSOR_SHACHOFEN_BIN")?)
            .arg(if profile.is_some() {
                "encode"
            } else {
                "decode"
            })
            .args(["--format", "v2", "--key-file", "key"]);
        if let Some(profile) = profile {
            cmd.arg("--ecc").arg(profile.ecc.to_string());
            if profile.compressed {
                cmd.arg("--compress");
            }
        }
        cmd.args(["in", "out"]);
    }
    ensure!(
        cmd.stdin(Stdio::null())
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
pub async fn receive(
    tx: &mut sqlx::Transaction<'_, sqlx::Sqlite>,
    id: &str,
    key: &[u8],
    input: &mut (impl tokio::io::AsyncRead + Unpin),
    size: usize,
) -> Result<()> {
    use tokio::io::AsyncReadExt;
    ensure!((1..=46 * 1024 * 1024).contains(&size));
    let mut sha = Sha256::new();
    let part = if Profile::configured()?.ecc == 0 {
        PART
    } else {
        PART / 2
    };
    let count = size.div_ceil(part);
    let shared: Option<i64> = if env::var("NETSOR_DEDUP").as_deref() == Ok("1") {
        sqlx::query_scalar("SELECT chat FROM entries WHERE id=? AND media")
            .bind(id)
            .fetch_optional(&mut **tx)
            .await?
    } else {
        None
    };
    for n in 0..count {
        let mut buf = Zeroizing::new(vec![0; part.min(size - n * part)]);
        input.read_exact(&mut buf).await?;
        sha.update(&*buf);
        if let Some(chat) = shared
            && buf.len() >= 65536
        {
            crate::blocks::store(tx, id, n as i64, chat, &buf).await?;
            continue;
        }
        let chunk = seal(key, &format!("chunk:{id}:{n}"), &buf)?;
        sqlx::query("INSERT INTO chunks VALUES(?,?,?)")
            .bind(id)
            .bind(n as i64)
            .bind(chunk)
            .execute(&mut **tx)
            .await?;
    }
    let header = format!("{count} {}", hex::encode(sha.finalize()));
    let manifest = seal(key, &format!("stream:{id}"), header.as_bytes())?;
    sqlx::query("UPDATE entries SET pending=? WHERE id=?")
        .bind(manifest)
        .bind(id)
        .execute(&mut **tx)
        .await?;
    Ok(())
}

fn encode(
    id: &str,
    key: &[u8],
    count: usize,
    hash: &str,
    profile: Profile,
    mut load: impl FnMut(usize) -> Result<Zeroizing<Vec<u8>>>,
    mut store: impl FnMut(usize, Vec<u8>) -> Result<()>,
) -> Result<()> {
    let mut sha = Sha256::new();
    for n in 0..count {
        let data = load(n)?;
        sha.update(&*data);
        let mut input = format!("NETSOR1 {id} {n} {count} {hash}\n").into_bytes();
        input.extend_from_slice(&data);
        let pgn = convert(key, &input, Some(profile))?;
        ensure!(convert(key, &pgn, None)? == input);
        store(n, pgn)?;
    }
    ensure!(hash == hex::encode(sha.finalize()));
    Ok(())
}
pub fn decode(
    id: &str,
    key: &[u8],
    count: usize,
    mut load: impl FnMut(usize) -> Result<Vec<u8>>,
    mut output: impl std::io::Write,
) -> Result<()> {
    let mut sha = Sha256::new();
    let mut hash = String::new();
    for n in 0..count {
        let plain = convert(key, &load(n)?, None)?;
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
        sha.update(&plain[end + 1..]);
        output.write_all(&plain[end + 1..])?;
    }
    ensure!(hash == hex::encode(sha.finalize()));
    Ok(())
}
async fn step(pool: &SqlitePool) -> Result<bool> {
    type Job = (String, Vec<u8>, Vec<u8>, u8, bool);
    let Some((id,wrapped,pending,ecc,compressed))=sqlx::query_as::<_,Job>(
        "UPDATE entries SET encoding=1,retry=unixepoch()+min(3600,10*(1<<min(9,failures))),failures=failures+1
         WHERE rowid=(SELECT rowid FROM live_entries WHERE encoding=0 AND pending IS NOT NULL AND event IS NOT NULL
         AND retry<=unixepoch() ORDER BY rowid LIMIT 1) RETURNING id,wrapped,pending,ecc,compressed")
        .fetch_optional(pool).await? else{return Ok(false)};
    let result = process_job(pool, &id, wrapped, pending, Profile { ecc, compressed }).await;
    // If SQLite is full or busy, retain ownership until the claim is released.
    // Losing the identifier here would strand the job until a service restart.
    loop {
        match sqlx::query("UPDATE entries SET encoding=0 WHERE id=? AND encoding=1")
            .bind(&id)
            .execute(pool)
            .await
        {
            Ok(_) => break,
            Err(_) if pool.is_closed() => return Err(anyhow!("pool closed")),
            Err(_) => {
                tokio::time::sleep(std::time::Duration::from_secs(2)).await;
            }
        }
    }
    result
}
async fn process_job(
    pool: &SqlitePool,
    id: &str,
    wrapped: Vec<u8>,
    pending: Vec<u8>,
    profile: Profile,
) -> Result<bool> {
    // Pending entries cannot be delivered or restored. Discard any interrupted attempt.
    sqlx::query("DELETE FROM parts WHERE entry=?")
        .bind(id)
        .execute(pool)
        .await?;
    let name = id.to_owned();
    let db = pool.clone();
    tokio::task::spawn_blocking(move || {
        let key = open(master()?, &name, &wrapped)?;
        let runtime = tokio::runtime::Handle::current();
        let streamed =
            sqlx::query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM chunks WHERE entry=?)")
                .bind(&name)
                .fetch_one(&db);
        let (legacy, count, hash) = if runtime.block_on(streamed)? {
            let header = open(&key, &format!("stream:{name}"), &pending)?;
            let (n, digest) = std::str::from_utf8(&header)?
                .split_once(' ')
                .ok_or(anyhow!("manifest"))?;
            (None, n.parse()?, digest.to_owned())
        } else {
            let bytes = open(&key, &name, &pending)?;
            let hash = hex::encode(Sha256::digest(&*bytes));
            let count = bytes.len().div_ceil(PART);
            (Some(bytes), count, hash)
        };
        drop(pending);
        let load = |n: usize| {
            if let Some(bytes) = &legacy {
                let chunk = &bytes[n * PART..bytes.len().min((n + 1) * PART)];
                ensure!(runtime.block_on(crate::health::available(
                    &db,
                    0,
                    chunk.len() as u64 * 18 + 65536,
                    false
                ))?);
                return Ok(Zeroizing::new(chunk.to_vec()));
            }
            let chunk = runtime.block_on(crate::blocks::load(&db, &name, &key, n))?;
            ensure!(runtime.block_on(crate::health::available(
                &db,
                0,
                chunk.len() as u64 * 18 + 65536,
                false
            ))?);
            Ok(chunk)
        };
        encode(&name, &key, count, &hash, profile, load, |n, pgn| {
            ensure!(runtime.block_on(crate::health::available(
                &db,
                pgn.len() as u64 * 2 + 65536,
                0,
                false
            ))?);
            let insert = sqlx::query("INSERT INTO parts(entry,n,pgn) VALUES(?,?,?)")
                .bind(&name)
                .bind(n as i64)
                .bind(pgn)
                .execute(&db);
            tokio::runtime::Handle::current().block_on(insert)?;
            Ok(())
        })
    })
    .await??;
    let mut tx = pool.begin_with("BEGIN IMMEDIATE").await?;
    sqlx::query("UPDATE entries SET pending=NULL,failures=0 WHERE id=?")
        .bind(id)
        .execute(&mut *tx)
        .await?;
    if sqlx::query_scalar::<_, bool>(
        "SELECT EXISTS(SELECT 1 FROM over_quota WHERE chat=(SELECT chat FROM entries WHERE id=?))",
    )
    .bind(id)
    .fetch_one(&mut *tx)
    .await?
    {
        tx.rollback().await?;
        sqlx::query("DELETE FROM parts WHERE entry=?")
            .bind(id)
            .execute(pool)
            .await?;
        sqlx::query(
            "UPDATE entries SET retry=unixepoch()+3600,failures=max(2,failures) WHERE id=?",
        )
        .bind(id)
        .execute(pool)
        .await?;
    } else {
        tx.commit().await?;
    }
    Ok(true)
}
pub async fn worker(pool: SqlitePool) {
    loop {
        if !helper_ready() {
            tokio::time::sleep(std::time::Duration::from_secs(2)).await;
            continue;
        }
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
    #[ignore = "requires pinned CLI"]
    fn compressed_ecc_roundtrip() {
        let key = random::<32>();
        let body = b"unicode test ".repeat(600);
        let pgn = convert(
            &key,
            &body,
            Some(Profile {
                ecc: 1,
                compressed: true,
            }),
        )
        .unwrap();
        assert_eq!(convert(&key, &pgn, None).unwrap(), body);
        if compact() {
            assert!(pgn.starts_with(b"NSV2\0"));
            let mut damaged = pgn.clone();
            damaged[0] ^= 1;
            assert!(render(damaged).is_err());
            assert!(render(b"unknown".to_vec()).is_err());
            assert!(render(b"[Shachofen broken".to_vec()).is_err());
            let carrier = render(pgn).unwrap();
            assert_eq!(render(carrier.clone()).unwrap(), carrier);
            assert_eq!(convert(&key, &carrier, None).unwrap(), body);
        }
    }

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
        let mut parts = vec![];
        let hash = hex::encode(Sha256::digest(input));
        let load = |n| Ok(Zeroizing::new(input.chunks(PART).nth(n).unwrap().to_vec()));
        encode(
            "test",
            &key,
            3,
            &hash,
            Profile::default(),
            load,
            |n, part| {
                assert_eq!(n, parts.len());
                parts.push(part);
                Ok(())
            },
        )
        .unwrap();
        assert_eq!(parts.len(), 3);
        let read = |key: &[u8], parts: &[Vec<u8>]| {
            let mut out = vec![];
            let load = |n: usize| Ok(parts[n].clone());
            decode("test", key, parts.len(), load, &mut out).map(|_| out)
        };
        assert_eq!(read(&key, &parts).unwrap(), input);
        assert!(read(&random::<32>(), &parts).is_err());
        parts.swap(0, 1);
        assert!(read(&key, &parts).is_err());
    }
}
