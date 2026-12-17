use sqlx::SqlitePool;
use std::time::Duration;
use tokio::time::sleep;

pub async fn expire(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    sqlx::query("DELETE FROM inbox WHERE state<>'pending' AND created<=unixepoch()-172800")
        .execute(pool)
        .await?;
    sqlx::query("DELETE FROM grants WHERE expires<=unixepoch()")
        .execute(pool)
        .await?;
    sqlx::query("DELETE FROM audit_events WHERE created<=unixepoch()-86400*(SELECT retention_days FROM settings)").execute(pool).await?;
    sqlx::query("DELETE FROM entries WHERE (dialog=0 AND deleted_at IS NULL AND created<=unixepoch()-86400) OR created<=unixepoch()-86400*coalesce((SELECT days FROM sources WHERE chat=entries.chat),(SELECT retention_days FROM settings))").execute(pool).await?;
    Ok(())
}

// Avoid repeating full retention scans for each part or each parallel worker.
pub async fn run(pool: SqlitePool) {
    loop {
        if expire(&pool).await.is_err() {
            eprintln!(r#"{{"operation":"expiry","error":"storage","retry":"backoff"}}"#);
        }
        sleep(Duration::from_secs(30)).await;
    }
}
