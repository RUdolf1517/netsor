# Development

Use Python 3.12, Rust 1.88 or newer with rustfmt and Clippy, a C compiler, Git and Cairo on Linux.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cargo build --locked
scripts/build-codec.sh
mkdir -p -m700 .run
NETSOR_RUNTIME_DIR="$PWD/.run" NETSOR_SHACHOFEN_BIN="$PWD/target/shachofen/release/shachofen" cargo test --locked -- --include-ignored
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ruff check bot tests
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
```

The Python integration tests use a temporary private socket and synthetic events. Tests requiring Shachofen are skipped if the CLI is absent. Rust tests use smaller chunks to exercise multipart paths. The host controller test substitutes service commands in a temporary directory.

For a Docker build run `scripts/codec-source.sh` first, then `docker build -t netsor:dev .`. The source script uses curl and sha256sum to verify the pinned archive before exporting Cargo files and crates to target/codec-src.tar. Both codec scripts accept a path to a clean local checkout at the pinned revision. For vps.sh set NETSOR_CODEC_SOURCE to that path.

## Data flow

Python receives Telegram updates and sends bounded JSON frames over a Unix socket to Rust. The engine enforces permissions and stores settings, event indices and jobs in SQLite. The input ZIP holds metadata, entities, original text, optional Markdown and attachment bytes. AES-256-GCM protects queued data and wraps a random key per entry.

The worker splits input into 3 MiB chunks. Each encrypted part contains a NETSOR1 header with record ID, sequence, total and SHA-256. The isolated netsor-v2 process uses the pinned Shachofen V2 Encoder with ECC 0 by default. Local parts have a five-byte NSV2 marker ending in NUL, then the upstream global header and authenticated records in wire order. The upstream carrier renders these records as PGN. Repacking the PGN must reproduce the original binary before delivery. Every part is decoded and compared byte for byte before publication. Failed jobs retry with increasing delays. The SDK binary format is separate from the CLI PGN carrier.

A manual engine process requires NETSOR_OWNER_ID, NETSOR_RUNTIME_DIR and NETSOR_DATABASE_PATH. Add NETSOR_MASTER_KEY_FILE and an absolute NETSOR_SHACHOFEN_BIN for archive support. The bot reads .env and accepts NETSOR_BOT_TOKEN or NETSOR_BOT_TOKEN_FILE. Run both under the same dedicated UID. A standalone process has no VPS controls.

## Media memory benchmark

Build the release engine and pinned codec first. On an idle Linux host with
systemd user scopes, cgroup v2 memory accounting and several GiB of scratch,
run both budgets from the repository root. The test uses a private disposable
database and a 45,000,000-byte random attachment. It checks the SHA-256 after
restoration. Use the scope peak for total memory including codec processes
and page cache. Per-process RSS peaks alone are not additive.

```bash
for limit in 512M 1G; do
  systemd-run --user --wait --pipe --collect --working-directory="$PWD" \
    -p MemoryAccounting=yes -p MemoryMax="$limit" -p MemorySwapMax=0 \
    --setenv=NETSOR_ENGINE="$PWD/target/release/netsor-engine" \
    "$PWD/.venv/bin/python" -m tests.bench_media
done
```

## RPC and regression checks

The Python operation client sends version 2. The engine accepts unversioned
and v1 requests during upgrades. Legacy settings frames keep their schema.
Operation names and required field types are validated before dispatch.
Inbox commands use typed payloads. Missing legacy retry flags default to false.
Explicit non-boolean retry flags are rejected before the queue is changed.
Delivery retries after a Telegram rate limit include the zero-based part
number `n`. Omitting `n` retries all uncertain parts of the entry after operator
confirmation. An explicit null or negative part number is invalid.
A null language reads the current preference. A null connection clears it.
Unknown operations and malformed requests return invalid. An unsupported
version returns version and the supported major. Denied actions return
denied, rate limits return limited and unavailable storage returns storage
or capacity. A capacity refusal leaves archive work pending without consuming
its processing failure budget. Redacted operation diagnostics contain the
operation, stable code and retry class. Never include request bodies in logs.

PR tests use isolated databases and synthetic events. The deterministic
fault tests replace the codec with a gated test double. Other integration
tests exercise the pinned binary. Run the longer workloads separately with
bash scripts/resource-tests.sh after building both release binaries.
Each memory scope runs 100,000 encrypted inbox events or the 45 MB media
round trip. Inspect systemd totals, latency, database growth and RSS in
the journal. A nonzero exit means at least one scope failed.

For weekly execution on a dedicated Linux test host, place these files under
~/.config/systemd/user/ and adjust the checkout path. Enable with
systemctl --user enable --now netsor-resilience.timer.

```ini
# netsor-resilience.service
[Service]
Type=oneshot
WorkingDirectory=%h/netsor
ExecStart=/bin/bash scripts/resource-tests.sh
TimeoutStartSec=17h
```

```ini
# netsor-resilience.timer
[Timer]
OnCalendar=Sun *-*-* 03:00:00
Persistent=true
[Install]
WantedBy=timers.target
```

The failover suite also tests an interrupted upload, a delete concurrent
with a save, an uncertain delivery across restart, loss of a grant or
expiry during decode, and restoring a pre-migration SQLite snapshot before
reapplying migrations. Network and low-space cases use fault injection.

### Alpha 4 smoke measurements

Single runs on a shared VPS with networking disabled. RSS is the sampled sum
across processes in KiB and can count shared pages more than once.

| Docker memory limit | 100 inbox events | p95 | Inbox RSS | 1 MB media round trip | Media RSS |
|---|---:|---:|---:|---:|---:|
| 512m | 6.74 s | 5.02 s | 46,704 | 14.68 s | 95,328 |
| 1g | 2.46 s | 1.43 s | 46,876 | 16.84 s | 93,652 |

Run the resources workflow on an isolated runner for the 100,000-event and
45 MB workloads. These short runs do not establish sustained capacity.

### Hosted resource measurements

[GitHub run 49878403339](https://github.com/RUdolf1517/netsor/actions/runs/49878403339)
used revision 5649f92. Each cell represents one run on a separate runner.
RSS sums process samples every 100 ms. Cgroup peaks include page cache.

| Limit | Workload | Seconds | RSS KiB | Cgroup peak bytes | Peak scratch bytes | Result |
|---|---|---:|---:|---:|---:|---|
| 512m | 100,000 updates | 64.76 | 53,212 | 47,927,296 | 13,827,776 | 1,544/s, p95 38 ms |
| 1g | 100,000 updates | 89.63 | 54,004 | 48,513,024 | 13,827,776 | 1,116/s, p95 52 ms |
| 512m | 45 MB media | 280.50 | 191,356 | 536,870,912 | 653,327,240 | SHA-256 matched |
| 1g | 45 MB media | 391.29 | 201,960 | 826,363,904 | 656,212,131 | SHA-256 matched |

Each media workload used a synthetic destination to bypass the per-chat
quota. Its final SQLite file occupied 570–571 MB. Allow extra headroom for
WAL, temporary files and backups. These runs exclude Telegram transport.
The 512m job reached its full cgroup limit. Keep one worker on small hosts.

Run **Codec comparison** manually in Actions to compare one and two workers
on four fixed input records with a 256 MiB database budget. Each profile
checks the recovered bytes and reports the PGN total separately from SQLite.

### V2 worker comparison

[Hosted comparison 50121849001](https://github.com/RUdolf1517/netsor/actions/runs/50121849001)
verified all 48 restorations. The batch mixes two 256 KiB pseudo-random
records with two repetitive records of almost the same length. Speed includes
queue pickup, encoding and the internal decode check. The independent final
restore is outside the speed measurement. ECC 1 was measured with compression.

| Limit | Workers | Profile | Records/s | PGN bytes | Sampled RSS KiB | Scratch bytes |
|---|---:|---|---:|---:|---:|---:|
| 512m | 1 | Default | 0.506 | 12226838 | 87300 | 20056578 |
| 512m | 1 | Compress | 0.804 | 6125938 | 71292 | 16260006 |
| 512m | 1 | Compress + ECC 1 | 0.626 | 9167218 | 82264 | 20057586 |
| 512m | 2 | Default | 0.803 | 12204654 | 97696 | 25981444 |
| 512m | 2 | Compress | 1.157 | 6117899 | 81140 | 14031186 |
| 512m | 2 | Compress + ECC 1 | 0.934 | 9158983 | 94904 | 18754167 |
| 1g | 1 | Default | 0.548 | 12231138 | 77568 | 19921580 |
| 1g | 1 | Compress | 0.857 | 6106905 | 73412 | 16223444 |
| 1g | 1 | Compress + ECC 1 | 0.668 | 9178341 | 85432 | 20075629 |
| 1g | 2 | Default | 0.838 | 12217355 | 92220 | 25981297 |
| 1g | 2 | Compress | 1.192 | 6113798 | 82356 | 14040943 |
| 1g | 2 | Compress + ECC 1 | 0.983 | 9174670 | 96812 | 18785010 |

Compression saved about half the PGN bytes on this particular mix. Already
compressed video may see little benefit. The results are single samples.
The compatibility job builds the previous engine at 548a3e6, creates a
V2 archive, discards the original database and checks a byte-for-byte export
using the current recovery command. Both releases use the same pinned CLI.

The separate SDK job step uses the matching shachofen-bridge example and
Python adapter extracted from the checksum-verified source. It round-trips
identical bytes with the same random key via both interfaces and checks that
SDK open rejects the PGN carrier. Keep the CLI alongside netsor-v2 for archive compatibility. Measurements above predate compact storage.

### Compact storage measurements

[Hosted run 50128276574](https://github.com/RUdolf1517/netsor/actions/runs/50128276574)
used 02bfef1 and the same 45,000,108-byte ZIP workload. SHA-256 matched
after restoration in each case.

| Limit | Local round trip | SQLite file bytes | Sampled RSS KiB | Scratch bytes |
|---|---:|---:|---:|---:|
| 512m | 5.56 s | 89,399,296 | 111,548 | 141,766,273 |
| 1g | 5.31 s | 89,399,296 | 111,652 | 138,620,440 |

The SQLite file includes pages freed after replacing the encrypted upload
chunks. SQLite can reuse them. These measurements exclude PGN rendering
and network transfer. Generating large chess files still consumes CPU and
bandwidth when a destination is configured.
