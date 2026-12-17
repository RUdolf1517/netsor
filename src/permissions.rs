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
            | "retry_render"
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

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Change {
    Grant {
        target: i64,
        chat: i64,
        on: bool,
        #[serde(default)]
        hours: i64,
    },
    ChatDays {
        chat: i64,
        days: i64,
    },
}

pub async fn apply(
    db: &SqlitePool,
    owner: i64,
    change: Change,
) -> anyhow::Result<serde_json::Value> {
    use serde_json::json;
    use sqlx::query;
    match change {
        Change::ChatDays { chat, days } => {
            if !(0..=3650).contains(&days) || chat <= 0 {
                return Ok(json!({"error":"invalid"}));
            }
            let changed = query("UPDATE sources SET days=nullif(?,0) WHERE chat=?")
                .bind(days)
                .bind(chat)
                .execute(db)
                .await?;
            if changed.rows_affected() != 1 {
                return Ok(json!({"error":"denied"}));
            }
        }
        Change::Grant {
            target: user,
            chat,
            hours,
            on,
        } => {
            if user <= 0
                || user == owner
                || !(0..=8760).contains(&hours)
                || (hours != 0 && chat == 0)
            {
                return Ok(json!({"error":"invalid"}));
            }
            let sql = match (chat, on) {
                (0, true) => "INSERT OR IGNORE INTO admins(uid) VALUES(?1)",
                (0, false) => "DELETE FROM admins WHERE uid=?1",
                (_, true) => {
                    "INSERT INTO grants(uid,chat,expires) VALUES(?1,?2,unixepoch()+3600*nullif(?3,0)) ON CONFLICT(chat,uid) DO UPDATE SET expires=excluded.expires"
                }
                (_, false) => "DELETE FROM grants WHERE uid=?1 AND chat=?2",
            };
            let mut q = query(sql).bind(user);
            if chat != 0 {
                q = q.bind(chat);
                if on {
                    q = q.bind(hours);
                }
            }
            q.execute(db).await?;
        }
    }
    Ok(json!({"ok":true}))
}
