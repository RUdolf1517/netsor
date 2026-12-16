use serde::Deserialize;
use serde_json::Value;
use std::sync::atomic::{AtomicU64, Ordering};

pub const VERSION: u64 = 2;
static ERRORS: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Operation {
    PinState,
    PinSet,
    PinVerify,
    PinRemove,
    Lock,
    List,
    Erase,
    EraseMine,
    ChatDays,
    Mark,
    Search,
    Restore,
    Grant,
    Audit,
    Rights,
    Overview,
    Destination,
    Source,
    Sources,
    Label,
    Candidates,
    Uncertain,
    Interactive,
    Enable,
    History,
    Dialog,
    Language,
    Status,
    Consent,
    Timer,
    Connect,
    Discover,
    Check,
    Save,
    Deleted,
    Next,
    Graphic,
    Ack,
    Retry,
    Cleanup,
    DeferCleanup,
    Cleaned,
    InboxPut,
    InboxRead,
    InboxClaim,
    InboxDone,
    InboxError,
    InboxStatus,
    InboxRetryDeletion,
    CleanupRetry,
    Metrics,
    Alarm,
}

#[derive(Deserialize)]
struct Header {
    user_id: i64,
    op: Operation,
}

// Keep legacy fields optional, but never silently reinterpret a malformed
// permission, transfer size or expiry. Borrow strings from the parsed frame.
#[derive(Deserialize)]
struct Options<'a> {
    #[serde(default)]
    hours: u16,
    #[serde(default)]
    size: usize,
    #[serde(default)]
    after: u64,
    #[serde(default)]
    offset: u64,
    #[serde(default)]
    media: bool,
    #[serde(default)]
    favorite: bool,
    #[serde(default)]
    stream: bool,
    #[serde(default)]
    edited: bool,
    #[serde(default)]
    on: Option<bool>,
    #[serde(default)]
    tag: Option<&'a str>,
    #[serde(default)]
    index: Option<&'a str>,
    #[serde(default)]
    query: Option<&'a str>,
}

impl Options<'_> {
    fn valid(&self, op: Operation, body: &Value) -> bool {
        let _flags = (self.media, self.favorite, self.stream, self.edited);
        if self.size > 46 * 1024 * 1024
            || self.after > i64::MAX as u64
            || self.offset > i64::MAX as u64
            || self.tag.is_some_and(|s| s.len() > 256)
            || self.index.is_some_and(|s| s.len() > 65536)
        {
            return false;
        }
        match op {
            Operation::Grant => {
                self.on.is_some() && self.hours <= 8760 && (self.hours == 0 || body["chat"] != 0)
            }
            Operation::Source | Operation::Consent | Operation::Timer => self.on.is_some(),
            Operation::Search => self
                .query
                .is_some_and(|s| !s.trim().is_empty() && s.len() <= 512),
            Operation::ChatDays => body["days"].as_u64().is_some_and(|n| n <= 3650),
            Operation::Save => (self.size > 0) != body["data"].is_string(),
            _ => true,
        }
    }
}

pub struct Request {
    pub op: Operation,
    pub body: Value,
}

pub fn parse(line: &str) -> Result<Option<Request>, &'static str> {
    use Operation::*;
    let body: Value = serde_json::from_str(line).map_err(|_| "invalid")?;
    if body.get("op").is_none() {
        return Ok(None);
    }
    if let Some(version) = body.get("version")
        && !matches!(version.as_u64(), Some(1 | VERSION))
    {
        return Err("version");
    }
    let Header { user_id, op } = Header::deserialize(&body).map_err(|_| "invalid")?;
    if user_id <= 0 {
        return Err("denied");
    }
    let fields: &[&str] = match op {
        Save => &["chat", "author", "mid", "revision"],
        Check => &["chat", "author"],
        Deleted | Graphic | Cleaned | DeferCleanup => &["chat", "mid"],
        ChatDays => &["chat", "days"],
        Grant => &["target", "chat"],
        Dialog | Discover | Timer | Consent | Source | Destination | Label => &["chat"],
        Ack => &["n", "mid"],
        InboxClaim | InboxDone | InboxError | InboxRetryDeletion => &["seq"],
        InboxPut => &["update_id"],
        _ => &[],
    };
    if fields.iter().any(|key| !body[*key].is_i64()) {
        return Err("invalid");
    }
    let strings: &[&str] = match op {
        Save | Check | Deleted | Timer | Discover => &["origin"],
        Mark | Erase | Restore | Graphic | Ack | Retry | History => &["id"],
        PinSet | PinRemove | PinVerify => &["code"],
        InboxPut => &["payload"],
        _ => &[],
    };
    if strings.iter().any(|key| !body[*key].is_string()) {
        return Err("invalid");
    }
    if !Options::deserialize(&body)
        .map_err(|_| "invalid")?
        .valid(op, &body)
    {
        return Err("invalid");
    }
    Ok(Some(Request { op, body }))
}

pub fn record(op: Operation, response: &Value) {
    if let Some(code) = response["error"].as_str() {
        ERRORS.fetch_add(1, Ordering::Relaxed);
        let retry = match code {
            "capacity" => "space",
            "storage" => "backoff",
            "limited" => "later",
            _ => "no",
        };
        eprintln!(r#"{{"operation":"{op:?}","error":"{code}","retry":"{retry}"}}"#);
    }
}

pub fn errors() -> u64 {
    ERRORS.load(Ordering::Relaxed)
}

pub fn failure(error: anyhow::Error) -> Value {
    let full = match error.downcast_ref::<sqlx::Error>() {
        Some(sqlx::Error::Database(db)) => db.code().as_deref() == Some("13"),
        _ => false,
    };
    let no_space = error
        .downcast_ref::<std::io::Error>()
        .is_some_and(|e| matches!(e.raw_os_error(), Some(28 | 122)));
    if full || no_space {
        serde_json::json!({"error":"capacity"})
    } else {
        serde_json::json!({"error":"storage"})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn contract() {
        let disk = std::io::Error::from_raw_os_error(28);
        assert_eq!(failure(disk.into())["error"], "capacity");
        assert_eq!(failure(anyhow::anyhow!("private"))["error"], "storage");
        assert!(parse(r#"{"user_id":1,"op":"status"}"#).is_ok());
        assert!(parse(r#"{"user_id":1,"op":"metrics","version":2}"#).is_ok());
        let next = r#"{"user_id":1,"op":"metrics","version":3}"#;
        assert_eq!(parse(next).err(), Some("version"));
        assert_eq!(parse("{").err(), Some("invalid"));
        assert!(parse(r#"{"user_id":1,"op":"save","chat":"abc"}"#).is_err());
    }
}
