use crate::crypto::{decode, open, seal};
use anyhow::{Result, ensure};
use serde::Deserialize;
use std::io::{Read, Seek, Write};
use std::{env, fs, io};
use zeroize::Zeroizing;

#[derive(Deserialize)]
struct Record {
    id: String,
    wrapped: String,
    count: usize,
}

pub fn run(owner: u64) -> Result<()> {
    let key = Zeroizing::new(fs::read(env::var("NETSOR_MASTER_KEY_FILE")?)?);
    ensure!(key.len() == 32);
    let args: Vec<_> = env::args().collect();
    let domain = format!("netsor-backup-v1:{owner}");
    let mut input = vec![];
    io::stdin().read_to_end(&mut input)?;
    match args.get(2).map(String::as_str) {
        Some("seal") => {
            let verifier = hex::decode(&args[3])?;
            let proof = open(&key, &owner.to_string(), &verifier)?;
            ensure!(&proof[..] == b"NETSOR");
            io::stdout().write_all(&seal(&key, &domain, &input)?)?;
        }
        Some("manifest") => {
            let data = open(&key, &domain, &input)?;
            io::stdout().write_all(&data)?;
        }
        Some("pack") => {
            ensure!(input.len() < 49_000_000);
            io::stdout().write_all(&crate::crypto::pack(&input)?)?;
        }
        Some("decode") => {
            let record: Record = serde_json::from_slice(&input)?;
            let id = record.id;
            let secret = open(&key, &id, &hex::decode(record.wrapped)?)?;
            let dir = std::path::Path::new(&args[3]);
            let mut out = tempfile::tempfile()?;
            let load = |n: usize| {
                let path = dir.join(format!("{id}-{}.pgn", n + 1));
                ensure!(path.metadata()?.len() < 49_000_000);
                Ok(fs::read(path)?)
            };
            decode(&id, &secret, record.count, load, &mut out)?;
            out.rewind()?;
            io::copy(&mut out, &mut io::stdout())?;
        }
        _ => anyhow::bail!("use python -m bot.recovery"),
    }
    Ok(())
}
