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
    RetryRender,
    Cleanup,
    DeferCleanup,
    Cleaned,
    InboxPut,
    InboxRead,
    InboxInvalid,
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
            Operation::Retry => body
                .get("n")
                .is_none_or(|v| v.as_i64().is_some_and(|n| n >= 0)),
            Operation::Ack => {
                body["n"].as_i64().is_some_and(|n| n >= 0)
                    && body["mid"].as_i64().is_some_and(|mid| mid > 0)
            }
            Operation::Grant => {
                self.on.is_some() && self.hours <= 8760 && (self.hours == 0 || body["chat"] != 0)
            }
            Operation::Source | Operation::Consent | Operation::Timer => self.on.is_some(),
            Operation::Search => self
                .query
                .is_some_and(|s| !s.trim().is_empty() && s.len() <= 512),
            Operation::ChatDays => body["days"].as_u64().is_some_and(|n| n <= 3650),
            Operation::Save => {
                if !body["album"].is_null()
                    && !body["album"]
                        .as_str()
                        .is_some_and(|s| !s.is_empty() && s.len() <= 128)
                {
                    return false;
                }
                match &body["data"] {
                    Value::Null => self.size > 0,
                    Value::String(data) => self.size == 0 && !data.is_empty(),
                    _ => false,
                }
            }
            Operation::Dialog => {
                let verify = body.get("verify").is_none_or(|v| {
                    v.as_array()
                        .is_some_and(|ids| ids.iter().all(Value::is_string))
                });
                verify
                    && body
                        .get("scope")
                        .is_none_or(|v| matches!(v.as_str(), Some("dialog" | "album" | "timeline")))
            }
            Operation::Connect => body["origin"].is_null() || body["origin"].is_string(),
            Operation::Language => body
                .get("lang")
                .is_none_or(|v| v.is_null() || matches!(v.as_str(), Some("ru" | "en"))),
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
    if !body.is_object() {
        return Err("invalid");
    }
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
        InboxInvalid | InboxClaim | InboxDone | InboxError | InboxRetryDeletion => &["seq"],
        InboxPut => &["update_id"],
        _ => &[],
    };
    if fields.iter().any(|key| !body[*key].is_i64()) {
        return Err("invalid");
    }
    let strings: &[&str] = match op {
        Save | Check | Deleted | Timer | Discover => &["origin"],
        Mark | Erase | Restore | Graphic | Ack | Retry | RetryRender | History => &["id"],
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

pub fn rejected(code: &str) {
    ERRORS.fetch_add(1, Ordering::Relaxed);
    let code = match code {
        "version" => "version",
        "denied" => "denied",
        _ => "invalid",
    };
    eprintln!(r#"{{"operation":"parse","error":"{code}","retry":"no"}}"#);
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
    fn retry_scope_cannot_widen_on_invalid_input() {
        let mut frame = serde_json::json!({"user_id":1,"op":"retry","id":"entry"});
        assert!(parse(&frame.to_string()).is_ok());
        assert!(matches!(
            crate::jobs::Command::deserialize(&frame),
            Ok(crate::jobs::Command::Retry { n: None, .. })
        ));
        for bad in [
            Value::Null,
            Value::from(-1),
            Value::from("0"),
            Value::from(false),
        ] {
            frame["n"] = bad;
            assert_eq!(parse(&frame.to_string()).err(), Some("invalid"));
        }
        frame["n"] = Value::from(0);
        assert!(parse(&frame.to_string()).is_ok());
        assert!(matches!(
            crate::jobs::Command::deserialize(&frame),
            Ok(crate::jobs::Command::Retry { n: Some(0), .. })
        ));
    }

    #[test]
    fn typed_storage_frames() {
        use crate::storage::Command;
        let mut frame = serde_json::json!({"user_id":1,"op":"save","chat":2,"author":2,
            "mid":3,"revision":4,"origin":"test","data":"YQ=="});
        assert!(matches!(
            Command::deserialize(&frame),
            Ok(Command::Save {
                data: Some("YQ=="),
                size: 0,
                ..
            })
        ));
        frame["size"] = serde_json::json!(12);
        assert_eq!(parse(&frame.to_string()).err(), Some("invalid"));
        frame.as_object_mut().unwrap().remove("data");
        frame["album"] = serde_json::json!("group");
        frame["index"] = serde_json::json!("line\n2");
        assert!(parse(&frame.to_string()).is_ok());
        assert!(matches!(
            Command::deserialize(&frame),
            Ok(Command::Save {
                data: None,
                size: 12,
                album: Some("group"),
                index: Some("line\n2"),
                ..
            })
        ));
        frame["album"] = serde_json::json!(false);
        assert_eq!(parse(&frame.to_string()).err(), Some("invalid"));
        let deleted = serde_json::json!({"op":"deleted","chat":2,"mid":3,"origin":"test"});
        assert!(matches!(
            Command::deserialize(&deleted),
            Ok(Command::Deleted { mid: 3, .. })
        ));
    }

    #[test]
    fn typed_queue_frames() {
        use crate::inbox::Command;
        let old = serde_json::json!({"op":"inbox_error","seq":5});
        assert!(matches!(
            Command::deserialize(&old),
            Ok(Command::InboxError {
                seq: 5,
                barrier: false,
                permanent: false
            })
        ));
        for bad in [
            serde_json::json!({"op":"inbox_error","seq":5,"barrier":"true"}),
            serde_json::json!({"op":"inbox_error","seq":5,"permanent":1}),
            serde_json::json!({"op":"inbox_read","seq":null}),
            serde_json::json!({"op":"inbox_done"}),
        ] {
            assert!(Command::deserialize(&bad).is_err());
        }
    }

    #[test]
    fn reject_unsafe_defaults() {
        for frame in [
            r#"{"user_id":1,"op":"connect","origin":false}"#,
            r#"{"user_id":1,"op":"dialog","chat":2,"verify":"invalid"}"#,
            r#"{"user_id":1,"op":"dialog","chat":2,"verify":[1]}"#,
            r#"{"user_id":1,"op":"language","lang":"invalid"}"#,
            "[]",
        ] {
            assert_eq!(parse(frame).err(), Some("invalid"));
        }
        assert_eq!(
            parse(r#"{"op":"status","user_id":0}"#).err(),
            Some("denied")
        );
        assert!(parse(r#"{"user_id":1,"op":"connect","origin":null}"#).is_ok());
        assert!(parse(r#"{"user_id":1,"op":"language","lang":null}"#).is_ok());
    }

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
