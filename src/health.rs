use anyhow::Result;
use serde_json::{Value, json};
use sqlx::{SqlitePool, query_scalar};
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};
use std::{env, fs};

static LAST_PRESSURE: AtomicU64 = AtomicU64::new(0);

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

const MIB: u64 = 1024 * 1024;

fn limit(name: &str, default: u64) -> Result<u64> {
    let n = match env::var(name) {
        Ok(value) => value.parse::<u64>()?,
        Err(_) => default,
    };
    Ok(n.saturating_mul(MIB))
}

fn free(path: &Path) -> Result<u64> {
    let stat = rustix::fs::statvfs(path)?;
    Ok(stat.f_bavail.saturating_mul(stat.f_frsize))
}

struct Budget {
    db: u64,
    wal: u64,
    disk: u64,
    scratch: u64,
    quota: u64,
    reserve: u64,
    scratch_reserve: u64,
    shared_disk: bool,
}

impl Budget {
    fn read() -> Result<Self> {
        let path = env::var("NETSOR_DATABASE_PATH")?;
        let scratch = env::var("NETSOR_RUNTIME_DIR")?;
        let wal = fs::metadata(format!("{path}-wal")).map_or(0, |m| m.len());
        Ok(Self {
            shared_disk: fs::metadata(&path)?.dev() == fs::metadata(&scratch)?.dev(),
            db: fs::metadata(&path)?.len(),
            wal,
            disk: free(Path::new(&path))?,
            scratch: free(Path::new(&scratch))?,
            quota: limit("NETSOR_QUOTA_MIB", 0)?,
            reserve: limit("NETSOR_MIN_FREE_MIB", 64)?,
            scratch_reserve: limit("NETSOR_SCRATCH_FREE_MIB", 4)?,
        })
    }

    fn fits(&self, growth: u64, scratch: u64) -> bool {
        let total = self.db.saturating_add(self.wal).saturating_add(growth);
        let shared_fits = !self.shared_disk
            || self.disk
                >= growth
                    .saturating_add(scratch)
                    .saturating_add(self.reserve.max(self.scratch_reserve));
        shared_fits
            && (self.quota == 0 || total <= self.quota)
            && self.disk >= self.reserve.saturating_add(growth)
            && self.scratch >= self.scratch_reserve.saturating_add(scratch)
    }
}

// A passive checkpoint leaves the WAL allocated. On quota pressure only,
// attempt a truncating checkpoint and charge live pages plus any remaining
// WAL against the admission budget. Never discount physical disk reserves.
pub async fn available(db: &SqlitePool, growth: u64, scratch: u64, recovery: bool) -> Result<bool> {
    let mut b = Budget::read()?;
    if b.fits(growth, scratch) {
        return Ok(true);
    }
    if b.quota == 0 || b.disk < b.reserve.saturating_add(growth) {
        LAST_PRESSURE.store(now(), Ordering::Relaxed);
        return Ok(false);
    }
    if b.wal > 0 {
        let _ = sqlx::query("PRAGMA wal_checkpoint(TRUNCATE)")
            .execute(db)
            .await;
    }
    let (pages, free_pages, size): (i64, i64, i64) = sqlx::query_as(
        "SELECT page_count,freelist_count,page_size FROM pragma_page_count,pragma_freelist_count,pragma_page_size",
    )
    .fetch_one(db)
    .await?;
    b = Budget::read()?;
    b.db = ((pages - free_pages) as u64).saturating_mul(size as u64);
    if recovery {
        b.quota = b.quota.saturating_add(MIB);
    }
    let fits = b.fits(growth, scratch);
    if !fits {
        LAST_PRESSURE.store(now(), Ordering::Relaxed);
    }
    Ok(fits)
}

pub fn expansion(size: u64) -> u64 {
    // Budget for PGN, WAL and checkpoint overlap, then check each actual part.
    size.saturating_mul(if crate::crypto::compact() { 7 } else { 36 })
        .saturating_add(MIB)
}

pub async fn report(db: &SqlitePool) -> Result<Value> {
    let b = Budget::read()?;
    let blocked: bool =
        query_scalar("SELECT EXISTS(SELECT 1 FROM inbox WHERE state='pending' AND unreadable=1)")
            .fetch_one(db)
            .await?;
    let (pending, age, failed): (i64, i64, i64) = sqlx::query_as(
        "SELECT count(*),coalesce(unixepoch()-min(created),0),count(*) FILTER(WHERE failures>1)
         FROM entries WHERE pending IS NOT NULL AND event IS NOT NULL",
    )
    .fetch_one(db)
    .await?;
    let (inbox, lost, uncertain, cleanup, rate): (i64, i64, i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM inbox WHERE state='pending'),
                (SELECT count(*) FROM inbox WHERE state IN ('failed','claimed')),
                (SELECT count(*) FROM parts WHERE state=3 OR (state=1 AND active_until<=unixepoch())),
                (SELECT count(*) FROM cleanup),
                (SELECT coalesce(sum(completed),0) FROM throughput WHERE minute>unixepoch()/60-5)",
    )
    .fetch_one(db)
    .await?;
    let ready: i64 = query_scalar(
        "SELECT count(*) FROM parts p JOIN entries e ON p.entry=e.id
         WHERE state=0 AND pending IS NULL AND event IS NOT NULL",
    )
    .fetch_one(db)
    .await?;
    let rss = fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            let line = s.lines().find(|line| line.starts_with("VmRSS:"))?;
            line.split_whitespace().nth(1)?.parse::<u64>().ok()
        })
        .map(|kb| kb * 1024);
    let helper = crate::crypto::helper_ready();
    let codec = helper
        && crate::crypto::master().is_ok()
        && env::var("NETSOR_SHACHOFEN_BIN").is_ok_and(|bin| Path::new(&bin).is_file());
    let backup = env::var("NETSOR_BACKUP_MARKER")
        .ok()
        .and_then(|path| fs::read_to_string(path).ok())
        .and_then(|stamp| stamp.trim().parse::<u64>().ok());
    let recent = now().saturating_sub(LAST_PRESSURE.load(Ordering::Relaxed)) < 90;
    Ok(json!({
        "db": b.db, "wal": b.wal, "free": b.disk, "scratch": b.scratch, "quota": b.quota,
        "pressure": recent || !b.fits(MIB, MIB), "rss":rss, "helper":helper, "codec":codec, "backup":backup,
        "pending":pending, "age":age, "failed":failed, "inbox":inbox, "lost":lost,
        "uncertain":uncertain, "ready":ready, "cleanup":cleanup, "completed_5m":rate,
        "blocked":blocked, "stalled":age>=900 && rate==0, "engine":env!("CARGO_PKG_VERSION"),
        "protocol":crate::protocol::VERSION, "errors":crate::protocol::errors()
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn disk_wal_and_scratch_recover() {
        let mut b = Budget {
            db: 20,
            wal: 4,
            disk: 10,
            scratch: 7,
            quota: 30,
            reserve: 4,
            scratch_reserve: 1,
            shared_disk: false,
        };
        assert!(b.fits(6, 6));
        assert!(!b.fits(7, 0));
        assert!(!b.fits(0, 7));
        b.wal += 1;
        assert!(!b.fits(6, 6));
        b.quota = 0;
        assert!(b.fits(6, 6));
        b.shared_disk = true;
        assert!(!b.fits(6, 1));
        assert!(b.fits(5, 1));
        b.disk -= 1;
        assert!(!b.fits(6, 6));
    }
}
