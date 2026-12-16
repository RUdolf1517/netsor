use crate::security;
use sqlx::SqlitePool;

pub async fn allowed(db: &SqlitePool, uid: i64, op: &str) -> Result<bool, sqlx::Error> {
    let protected = matches!(
        op,
        "list"
            | "erase"
            | "erase_mine"
            | "chat_days"
            | "mark"
            | "search"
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
            | "metrics"
    );
    Ok(!protected || security::access(db, uid).await?)
}

pub async fn admin(db: &SqlitePool, uid: i64, root: bool) -> Result<bool, sqlx::Error> {
    Ok(root
        || sqlx::query_scalar::<_, bool>("SELECT EXISTS(SELECT 1 FROM admins WHERE uid=?)")
            .bind(uid)
            .fetch_one(db)
            .await?)
}
