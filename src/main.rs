mod archive;
mod blocks;
mod catalog;
mod crypto;
mod dialog;
mod health;
mod inbox;
mod jobs;
mod maintenance;
mod permissions;
mod protocol;
mod recovery;
mod rotation;
mod security;
mod storage;
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::{
    SqlitePool,
    sqlite::{SqliteConnectOptions, SqliteJournalMode},
};
use std::{
    env, fs,
    os::unix::fs::{FileTypeExt, MetadataExt, PermissionsExt},
    path::PathBuf,
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    net::{UnixListener, UnixStream},
    time::timeout,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    user_id: u64,
    #[serde(default)]
    set: Option<(String, i64)>,
}

async fn execute(pool: &SqlitePool, owner: u64, line: &str) -> Result<Value, sqlx::Error> {
    let Ok(req) = serde_json::from_str::<Request>(line) else {
        return Ok(json!({"error":"invalid"}));
    };
    if req.user_id != owner {
        return Ok(json!({"error":"denied"}));
    }
    if let Some((name, v)) = req.set {
        if !security::access(pool, owner as i64).await? {
            return Ok(json!({"error":"denied"}));
        }
        let valid = match name.as_str() {
            "graphics" | "edits" | "deletions" | "dialog" | "media" | "opt_in" | "search" => {
                matches!(v, 0 | 1)
            }
            "retention_days" => (1..=3650).contains(&v),
            "markdown_threshold" => (1..=100000).contains(&v),
            _ => false,
        };
        if !valid {
            return Ok(json!({"error":"invalid"}));
        }
        // Column names are restricted to the literal allowlist above.
        sqlx::query(&format!("UPDATE settings SET {name}=? WHERE id=1"))
            .bind(v)
            .execute(pool)
            .await?;
    }
    let (opt_in, search, edits): (bool, bool, bool) =
        sqlx::query_as("SELECT opt_in,search,edits FROM settings")
            .fetch_one(pool)
            .await?;
    let (graphics,dialog,deletions,media,retention_days,markdown_threshold):(bool,bool,bool,bool,i64,i64)=sqlx::query_as("SELECT graphics,dialog,deletions,media,retention_days,markdown_threshold FROM settings WHERE id=1").fetch_one(pool).await?;
    Ok(
        json!({"edits":edits,"opt_in":opt_in,"search":search, "graphics":graphics,"dialog":dialog,"deletions":deletions,"media":media,"retention_days":retention_days,"markdown_threshold":markdown_threshold }),
    )
}

async fn serve(mut stream: UnixStream, pool: SqlitePool, owner: u64) -> std::io::Result<()> {
    let mut line = String::new();
    let mut reader = BufReader::new(&mut stream);
    timeout(
        Duration::from_secs(30),
        (&mut reader).take(66_000_000).read_line(&mut line),
    )
    .await??;
    let mut output = None;
    if !line.ends_with('\n') {
        return Ok(());
    }
    let mut restore_actor = None;
    let result = match protocol::parse(&line) {
        Ok(Some(request)) => {
            let op = request.op;
            if matches!(op, protocol::Operation::Restore) {
                restore_actor = request.body["user_id"].as_i64();
            }
            let response =
                archive::handle(&pool, owner as i64, request.body, &mut reader, &mut output)
                    .await
                    .unwrap_or_else(protocol::failure);
            protocol::record(op, &response);
            response
        }
        Ok(None) => execute(&pool, owner, &line)
            .await
            .unwrap_or_else(|_| json!({"error":"storage"})),
        Err(code) => {
            protocol::rejected(code);
            json!({"error":code,"supported":protocol::VERSION})
        }
    };
    if let Some(uid) = restore_actor {
        let action = if result.get("error").is_some() {
            "restore_failed"
        } else {
            "restore_ready"
        };
        sqlx::query("INSERT INTO audit_events(actor,action) VALUES(?,?)")
            .bind(uid)
            .bind(action)
            .execute(&pool)
            .await
            .map_err(std::io::Error::other)?;
    }
    stream.write_all(format!("{result}\n").as_bytes()).await?;
    if let Some(mut file) = output {
        use std::io::{Read, Seek};
        file.rewind()?;
        let mut buf = vec![0; 65536];
        loop {
            let n = file.read(&mut buf)?;
            if n == 0 {
                break;
            }
            stream.write_all(&buf[..n]).await?;
        }
    }
    Ok(())
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let owner = env::var("NETSOR_OWNER_ID")?.parse::<u64>()?;
    if owner == 0 {
        return Err("invalid owner".into());
    }
    if env::args().nth(1).as_deref() == Some("recovery") {
        if env::args().nth(2).as_deref() == Some("rotate") {
            let args: Vec<_> = env::args().collect();
            if args.len() != 6 {
                return Err("use netsor-recovery rotate".into());
            }
            rotation::rotate(owner, args[3].as_ref(), args[4].as_ref(), &args[5]).await?;
            return Ok(());
        }
        recovery::run(owner)?;
        return Ok(());
    }
    let dir = PathBuf::from(env::var("NETSOR_RUNTIME_DIR")?);
    let meta = fs::symlink_metadata(&dir)?;
    if !meta.is_dir() || meta.permissions().mode() & 0o077 != 0 {
        return Err("private runtime directory required".into());
    }
    let path = dir.join("engine.sock");
    if fs::symlink_metadata(&path).is_ok_and(|m| m.file_type().is_socket())
        && matches!(UnixStream::connect(&path).await,Err(e) if e.kind()==std::io::ErrorKind::ConnectionRefused)
    {
        fs::remove_file(&path)?
    }
    let listener = UnixListener::bind(&path)?;
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600))?;
    crypto::init_scratch(&dir)?;
    let pool = SqlitePool::connect_with(
        SqliteConnectOptions::new()
            .filename(env::var("NETSOR_DATABASE_PATH")?)
            .create_if_missing(true)
            .busy_timeout(Duration::from_secs(15))
            .foreign_keys(true)
            .journal_mode(SqliteJournalMode::Wal),
    )
    .await?;
    // Early alpha.3 installations used version 8 for dialog capture.
    // Only relabel the byte-identical migration, never a different schema.
    let migrations = sqlx::migrate!();
    if sqlx::query_scalar::<_, bool>(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE name='_sqlx_migrations')",
    )
    .fetch_one(&pool)
    .await?
    {
        let dialog = migrations
            .iter()
            .find(|m| m.version == 12)
            .expect("dialog migration");
        sqlx::query(
            "UPDATE _sqlx_migrations SET version=12 WHERE version=8 AND checksum=? AND success=1",
        )
        .bind(dialog.checksum.as_ref())
        .execute(&pool)
        .await?;
    }
    migrations.run(&pool).await?;
    sqlx::query("UPDATE pins SET unlocked_until=0")
        .execute(&pool)
        .await?;
    sqlx::query("INSERT INTO settings(id,retention_days,markdown_threshold) VALUES(1,?,?) ON CONFLICT(id) DO NOTHING")
 .bind(env::var("NETSOR_RETENTION_DAYS").unwrap_or("30".into()).parse::<i64>()?)
 .bind(env::var("NETSOR_MARKDOWN_THRESHOLD").unwrap_or("2000".into()).parse::<i64>()?).execute(&pool).await?;
    crypto::init(&pool, owner).await?;
    if crypto::master().is_ok() {
        let workers = env::var("NETSOR_WORKERS")
            .unwrap_or("1".into())
            .parse::<usize>()?;
        if !(1..=4).contains(&workers) {
            return Err("NETSOR_WORKERS must be 1..4".into());
        }
        crypto::Profile::configured()?;
        sqlx::query("UPDATE entries SET encoding=0 WHERE encoding=1")
            .execute(&pool)
            .await?;
        tokio::spawn(maintenance::run(pool.clone()));
        for _ in 0..workers {
            tokio::spawn(crypto::worker(pool.clone()));
        }
    }
    let slots = std::sync::Arc::new(tokio::sync::Semaphore::new(16));
    loop {
        let permit = slots.clone().acquire_owned().await?;
        let (stream, _) = listener.accept().await?;
        if stream.peer_cred()?.uid() == meta.uid() {
            let db = pool.clone();
            tokio::spawn(async move {
                let _permit = permit;
                let _ = timeout(Duration::from_secs(10800), serve(stream, db, owner)).await;
            });
        }
    }
}
