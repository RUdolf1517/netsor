// Built inside the checksum-pinned Shachofen workspace. All encryption,
// authentication, record sizing and PGN rendering belong to upstream V2.
use shachofen_carrier::archive;
use shachofen_v2::{
    DEFAULT_SIZE, Header,
    encrypted::{
        Credential, Suite,
        ecc::{Archive, Encoder, Layout, record_lengths},
    },
};
use std::{
    env,
    error::Error,
    fs::{self, File},
    io::{self, BufWriter, Read, Write},
};
use zeroize::Zeroizing;
type Result<T> = std::result::Result<T, Box<dyn Error>>;
const MAGIC: &[u8] = b"NSV2\0";
const LIMIT: u64 = 4 << 20;
fn unpack(mut src: &[u8]) -> Result<Archive> {
    src = src.strip_prefix(MAGIC).ok_or("format")?;
    let mut global = [0u8; 64];
    src.read_exact(&mut global)?;
    let mut records = Vec::new();
    for size in record_lengths(&global, LIMIT, 2048)? {
        let (part, rest) = src.split_at_checked(size).ok_or("short record")?;
        records.push(Some(part.to_vec()));
        src = rest;
    }
    if !src.is_empty() {
        return Err("trailing bytes".into());
    }
    Ok(Archive { global, records })
}
fn main() -> Result<()> {
    let args: Vec<_> = env::args().collect();
    if args.get(1).map(String::as_str) == Some("--version") {
        println!("netsor-v2 1");
        return Ok(());
    }
    let data = Zeroizing::new(fs::read("in")?);
    let mut out = BufWriter::new(File::create_new("out")?);
    match args.get(1).map(String::as_str) {
        Some("seal") => {
            let key = Credential::read_key(File::open("key")?)?;
            let compress = args[3] == "1";
            let mut input = Zeroizing::new(Vec::new());
            if compress {
                input.extend_from_slice(&(data.len() as u64).to_le_bytes());
                zstd::stream::copy_encode(data.as_slice(), &mut *input, 3)?;
            }
            let bytes = if compress {
                input.as_slice()
            } else {
                data.as_slice()
            };
            if bytes.len() as u64 > LIMIT {
                return Err("oversize".into());
            }
            out.write_all(MAGIC)?;
            Encoder {
                header: Header::new(bytes.len() as u64, DEFAULT_SIZE)?,
                suite: Suite::default(),
                layout: Layout::new(8, args[2].parse()?)?,
                compressed: compress,
            }
            .write(bytes, &key, Vec::new(), |_, record| out.write_all(record))?;
        }
        Some("open") => {
            let key = Credential::read_key(File::open("key")?)?;
            let a = unpack(&data)?;
            let mut plain = Zeroizing::new(Vec::new());
            a.decrypt(&mut *plain, LIMIT, &key)?;
            if a.compressed() {
                let mut src = plain.as_slice();
                let mut len = [0; 8];
                src.read_exact(&mut len)?;
                let n = u64::from_le_bytes(len);
                if n > LIMIT {
                    return Err("length".into());
                }
                let mut z = zstd::stream::Decoder::new(src)?;
                z.window_log_max(23)?;
                if io::copy(&mut z.take(n + 1), &mut out)? != n {
                    return Err("length".into());
                }
            } else {
                out.write_all(&plain)?;
            }
        }
        Some("render") => archive::write(&unpack(&data)?, &mut out).map_err(io::Error::other)?,
        Some("pack") => {
            let a = archive::read_stream(data.as_slice(), LIMIT, 2048).map_err(io::Error::other)?;
            out.write_all(MAGIC)?;
            out.write_all(&a.global)?;
            for record in a.records {
                out.write_all(&record.ok_or("missing")?)?;
            }
        }
        _ => return Err("operation".into()),
    }
    out.flush()?;
    Ok(())
}
