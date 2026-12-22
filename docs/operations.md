# Updates, restarts and recovery

## Routine updates

For a standalone installation, run `bash netsor-install.sh update` from the directory where you saved the installer, or use the [one-line update command](../README.md#updates). It detects the installed mode and stages the current main branch without prompting for credentials. The active database, key and service configuration stay in place.

From an original, clean Git checkout, run `./scripts/update.sh`. This fast-forwards main from origin and builds a candidate for the installed mode. Use this shortcut only if you trust that remote to supply host installation code. No archive restart occurs during the build.

For a reviewed tag, check it out yourself and run the matching command:

```bash
./scripts/vps.sh docker stage
# Or, for a native installation
./scripts/vps.sh native stage
```

Review the release ID under **Settings → Server**. Select **Install** and confirm within two minutes. A different staged release invalidates the confirmation. The bot may be offline for a minute or more. Reopen /server for the result. For restarts, select **Restart NETSOR**. Wait for any active restoration or delivery to finish first.

The host accepts a fixed update check, a restart or the exact staged release ID. A systemd path unit watches for requests. The bot cannot pass a Git URL, choose a shell command or reboot the machine. Host scripts and service units remain root-managed. Review changes to these files separately when upgrading between deployment layouts.

Existing installations need the updated host tools for activation recovery and locked Docker tagging. From the reviewed checkout, run `sudo install -m755 scripts/netsorctl /usr/local/sbin/netsorctl` and `sudo install -m755 deployment/updates.py /usr/local/sbin/netsor-stage`. After an interrupted activation, run `sudo netsorctl status` before staging again. The controller checks the active link and readiness marker under the maintenance lock. If the running release cannot be identified, inspect the service logs before continuing.

Rebuild and deploy the matching `netsor-v2` alongside Shachofen, including with `NETSOR_COMPACT=0`. Startup checks its version. If the helper disappears, delivery pauses until it is available again.

## Terminal controls

```bash
sudo netsorctl status
sudo netsorctl restart
sudo netsorctl update
sudo systemctl status netsor-control.path
sudo journalctl -u netsor-control.service -n 50 --no-pager
```

An update stops the stack, snapshots SQLite, checks the snapshot, switches the release link and starts the candidate. A readiness marker follows a successful engine connection and Telegram getMe. If startup fails, the controller attempts to restore the previous release and database. A broken token or outage can also prevent the previous bot from starting. Use the host logs if the panel is unavailable. A failed operation may require manual recovery, especially after power loss.

Snapshots can include keys for records deleted later. Restrict their lifetime. Old releases, images and backups remain on disk. Check free space before updating. Keep a working release and a tested backup.

## Backup and recovery

Install the sqlite3 utility. Store snapshots and master keys in separate protected locations. Preserve the exact codec binary or Docker image, owner ID and release revision.

```bash
sudo sqlite3 /var/lib/netsor/archive.db ".backup '/root/netsor-backup.db'"
sudo sqlite3 /root/netsor-backup.db 'PRAGMA integrity_check'
```

For manual recovery stop the path unit first. Stop netsor-bot and netsor-engine in that order, or stop netsor-docker. Preserve the current database, WAL and SHM files together outside the service directory. Put the verified backup into an empty /var/lib/netsor directory owned by netsor with mode 0700. Set archive.db to netsor:netsor and 0600. Restore the original key as root:root 0600 for native or root:netsor 0440 for Docker. Check the installed version and owner ID. Earlier snapshots can requeue already delivered files. Inspect pending work before resuming the services. Start the stack and path unit, then restore a synthetic record to confirm recovery.

## Troubleshooting

- **No Business events** — check Telegram account connection permissions and selected chats. Disable any other polling instance or webhook for this token.
- **No Install button** — prepare a candidate on the VPS. Confirm the mode with `sudo netsorctl status`.
- **Missing delivery** — inspect the destination for the record ID before retrying. Ambiguous Telegram responses may otherwise cause duplicates.
- **Queue growing** — inspect free space, tmpfs, permissions and the engine log. The default is one background worker.

## Offline snapshots and export

Use the release's Python 3.12 environment and engine. No bot token or running
Telegram process is required. Set NETSOR_OWNER_ID, NETSOR_MASTER_KEY_FILE,
NETSOR_SHACHOFEN_BIN and NETSOR_RUNTIME_DIR (an existing private directory)
as for the engine. NETSOR_ENGINE defaults to netsor-engine on PATH.
Run from the release directory as an account with read access to the key
and database. Use a private, encrypted backup volume.

```bash
umask 077
python -m bot.recovery backup /var/lib/netsor/archive.db /mnt/private/netsor --keep 7
python -m bot.recovery verify "$SNAPSHOT"
python -m bot.recovery restore "$SNAPSHOT" "$ENTRY_ID" ./restored.zip
python -m bot.recovery restore "$SNAPSHOT" "$ENTRY_ID" ./external.zip --parts ./pgn
```

SNAPSHOT is the directory printed by backup. ENTRY_ID is the 24-character ID
on the archive post. For external recovery place manifest.enc in SNAPSHOT,
and the exact files named ID-1.pgn, ID-2.pgn and so on in ./pgn. The
database is optional in that mode. The output is plaintext. Existing files
are never overwritten. Preserve the master key separately, the owner ID and
the pinned Shachofen binary. Backups made from earlier compatible NETSOR1
databases use the same decoder. The manifest includes only completed items.
Queued data is preserved in the full SQLite copy.

The encrypted manifest authenticates the database digest and ordered encrypted part
hashes. For compact records, an external PGN is repacked into the binary representation before hash comparison. Verification checks the snapshot bytes and SQLite integrity. A local
export also verifies the decoded content. Test exports regularly. SQLite
metadata is not encrypted by the snapshot tool. Old copies may restore
deleted entries and contain queued events. Restrict access and lifetime.

### Scheduled backups

New Docker and native installs enable `netsor-backup.timer`. It runs daily between 03:15 and 03:30 UTC and catches up after downtime. The job verifies each SQLite snapshot and its encrypted manifest before rotating the seven most recent snapshots for the active key. Daily snapshots live under `/var/backups/netsor-daily`. Pre-update snapshots use a separate path. Mount a private encrypted volume at the daily path if available. A local copy alone cannot recover a lost disk.

For an existing installation, review any custom backup units before installing the supplied service. The helper replaces the NETSOR backup service and timer. Run from a trusted checkout after upgrading. Restart once to reload the health marker path.

```bash
sudo scripts/install-backups.sh
sudo netsorctl restart
sudo systemctl start netsor-backup.service
systemctl list-timers netsor-backup.timer
```

Check the last verified timestamp in `/health`. The marker is written to `/var/lib/netsor/backup-state/netsor-verified.timestamp`. Copy verified snapshots to independent storage and keep the master key separately. Verify a local export before relying on a backup. A snapshot can still contain keys for deleted records until all copies expire.

### Offline master key rotation

Use a private working directory and a trusted checkout with the release engine and Python environment built. Stop capture for the final cutover and take a fresh verified snapshot. Keep the original key, database and snapshot together as a matching rollback set, stored with separate access controls. Verify the old snapshot before proceeding. Ensure enough space for the output and another verified copy. The following commands assume the environment described above.

```bash
umask 077
scripts/netsor-recovery verify "$SNAPSHOT"
# Create the key once. Keep this file outside both snapshot directories.
(set -C; head -c 32 /dev/urandom > "$NEW_KEY")
scripts/netsor-recovery rotate "$SNAPSHOT" "$PRIVATE_OUTPUT" "$NEW_KEY"
NETSOR_MASTER_KEY_FILE="$NEW_KEY" scripts/netsor-recovery backup "$PRIVATE_OUTPUT/archive.db" "$NEW_SNAPSHOTS" --keep 7
```

If interrupted, repeat only the rotate command with the same arguments. Authenticated batches allow a restart without exposing the live database to partial changes. The engine rewraps entry keys, shared block keys, PIN verifiers, source labels, inbox data and the owner verifier. PGNs keep their record keys. No key material is sent to Telegram. Test an offline export from the new snapshot with the new key and compare it with an export using the original pair. Follow the stopped-service restore procedure above to activate the new database and key together. If verification fails, restore the original pair. Never mix WAL files or keys from different generations. The rotation command never switches the live key. Old snapshots require their old key and need separate retention management.

### Codec and worker options

Set these in `/etc/netsor/engine.env` and restart. New records remember their pinned revision, PGN format, ECC and compression options. Legacy records default to V2 with ECC and compression off. The pinned SDK seal/open interface emits binary messages. Keep the pinned CLI and its companion netsor-v2 together, including on offline recovery hosts. Legacy PGNs remain readable.

| Variable | Default | Scope |
| --- | --- | --- |
| NETSOR_WORKERS | 1 | 1–4 concurrent encoding jobs. Start with one on small hosts. Each worker verifies every part before delivery. |
| NETSOR_ECC | 0 | 0–8 parity records per eight chunks. Higher values increase storage. |
| NETSOR_COMPRESS | 0 | Set to 1 for V2 Zstd compression. Compressed length is observable. |
| NETSOR_COMPACT | 1 | Store new V2 records as binary and render PGN at delivery. Set 0 for direct CLI PGN storage. Existing rows keep their format. |
| NETSOR_DEDUP | 0 | Set to 1 to share identical media blocks of at least 64 KiB within a single chat. Equality within the chat is observable. Each PGN remains independent. |

## Interrupted work and retries

Telegram updates, including control messages, are encrypted and committed to
SQLite before advancing the Telegram offset. This short-lived queue can contain
events that are later excluded from the archive. Completed payloads are cleared.
Event IDs and outcomes are retained for 48 hours from receipt. Pending work
survives a restart. Independent chats can progress during one media download.
Connection changes and chat timers preserve ordering. Investigate stalled
barriers promptly. Normal archive jobs stop after five processing errors.
Permanent unavailable events are marked failed immediately. Telegram network
and server errors, connection resets, timeouts and disk pressure leave the
archive event pending without consuming its failure budget. RetryAfter delays
are respected separately. Claimed interactive controls are never replayed. The owner can inspect counts with /inbox.

For a failed Business deletion notification, open **Server → Queue → Incoming events**
or send `/inbox` in the private bot chat. The owner can select one of the five
oldest retryable events by UTC receipt time and sequence number, then confirm.
Retries move to the back of the queue with the same Telegram update ID and
original receipt time. The encrypted notification expires 48 hours after receipt.
Manual retries cannot recover expired messages, bypass current chat permissions,
or recover notifications discarded by older releases. The default incoming
buffer lasts only 24 hours, so retry promptly. Use `/retrycleanup` separately
when Telegram has refused to remove a post from the archive group.

A claimed command may have run before a crash. Check its effect before
manually repeating it. Claimed commands are never replayed automatically.

Media is downloaded to an anonymous ZIP file, capped during transfer and
sent in 64 KiB blocks over the private same-UID socket. Allow private scratch
space for ZIPs and codec files. On tmpfs this counts against memory. New
pending records use authenticated 3 MiB chunks. Old pending records still
use their original format. Partial encodes are hidden until verified.
Interrupted uploads roll back. Restores are verified in anonymous scratch
files before the final access check and binary transfer.

After a refused deletion, restore bot permissions in the group. The bot
warns once, retries after five minutes and then daily. The owner can use
/retrycleanup to make deferred deletions eligible now. Only successful
deletions or a Telegram response that the post is missing clear the task.
Old posts may require manual removal.

## Monitoring and storage budgets

Use /health, /queue and /diagnostics privately as the owner. The same
panels are available from /server. PIN locks apply. RAM is Linux RSS of
the engine alone. Codec status checks the initialized key and binary
presence. An unconfirmed Telegram delivery needs manual inspection before
retry. The throughput window includes the current and four previous UTC
minute buckets. A pending job at least 15 minutes old with no recent
completions triggers a warning. A long encoding can also trigger it.
The bot checks once a minute and sends at most one generic warning every
30 minutes per process, without record identifiers or queue contents.

| Variable | Default | Scope |
| --- | ---: | --- |
| NETSOR_QUOTA_MIB | 0 | Engine admission budget for SQLite plus WAL. Zero disables the cap. |
| NETSOR_MIN_FREE_MIB | 64 | Keep free on the database and backup volumes. Set in both environments. |
| NETSOR_SCRATCH_FREE_MIB | 4 | Free reserve in the engine runtime directory. |
| NETSOR_BACKUP_QUOTA_MIB | 0 | Total size under the private backup directory, including the next snapshot. Zero disables the cap. |
| NETSOR_BACKUP_MARKER | unset | Absolute shared path ending in netsor-verified.timestamp, writable by the backup job and readable by the engine. |

These are admission checks. Concurrent filesystem writes and SQLite overhead
can exceed an estimate. Use a filesystem quota for a hard limit. New archives
reserve an estimated 36 times the input plus 1 MiB for expansion and WAL
overlap. The encoder checks scratch and each actual part separately.
On quota pressure the engine attempts a truncating WAL checkpoint and counts live pages plus any remaining WAL. Physical free-space checks still apply. Small private owner commands, owner callbacks and private withdrawals (up to 16 KiB each) can use up to 1 MiB of additional admission budget for recovery. A full filesystem, an exhausted recovery allowance or an earlier uncommitted Telegram batch can still require host intervention.
Budget for both the next snapshot and all existing retained copies.
The optional timestamp records the last verified backup created by the CLI.
For Docker, mount the timestamp location into both environments.
A dash indicates missing data.

If a limit blocks intake, free space or raise the relevant budget and
restart after changing environment variables. Pending inbox events remain
stored. Telegram retains unacknowledged updates only for a limited time.
Archive retention still applies. The pressure flag lasts 90 seconds after
a rejected request. Inspect disk, WAL and scratch usage before retrying.

## Recovering an interrupted inbox or delivery

An unreadable update remains encrypted and pending. The owner can inspect its sequence with `/inbox`. Earlier readable events can complete. Later archive events wait because the damaged item may change consent or connection state. For a schema mismatch deploy a compatible bot and restart. For damaged storage stop processing, preserve the current database with its WAL, and recover the original pending payload from a verified copy with the same sequence, update ID and key generation. Keep the current claim and withdrawal records. Never skip the row or reset claimed commands. If no verified copy exists keep intake paused for manual reconciliation. The reader retries automatically after repair.

The delivery worker records one outstanding Telegram receipt in a private file under `/var/lib/netsor-control/inbox/receipts` on managed hosts or `NETSOR_RUNTIME_DIR/receipts` otherwise. Keep this directory across bot restarts. A volatile runtime directory does not survive a host reboot. The journal stores identifiers only and is removed after acknowledgment. A crash between Telegram accepting the send and local persistence can still require manual inspection.

## Automatic staging

Fresh managed installations enable two modes. Both require trust in the NETSOR repository and GitHub Actions workflow. Source builds execute code from main as root. Successful CI and artifact digests cannot protect against a compromised publisher.

- **Automatic** — `netsor-update.timer` runs at 06:00 server local time, catching up after downtime. The service checks the latest main revision against a successful push run of this repository’s CI. It checks main again before activation and passes the exact verified release and revision to the controller. A separately prepared manual release takes priority and is never automatically activated. CI failures or an unready main leave the running installation in place.
- **Manual** — send `/update` or use **Server → Check for updates**. The private owner panel requests a check through `netsor-stage.path`. The host prepares a candidate. Confirm its version to install immediately. A candidate prepared this way is also eligible for the next daily run. The owner receives status messages after checks and restarts. The four public commands remain unchanged.

On an existing managed VPS, use the [one-time installer](../README.md#updates) with `enable-updates`, or from a trusted checkout:

```bash
sudo scripts/install-tools.sh --daily
sudo systemctl start netsor-update.service
sudo systemctl list-timers netsor-update.timer
sudo netsorctl status
```

The first command replaces the old six-hour staging schedule. The second can immediately install and restart. Ordinary app updates leave the root-owned tools and service units separate. Allow at least 2 GiB free and extra space for a build. With public GitHub access and curl, the host builds the verified source locally. Native builds require Python 3.12 and root's configured Rust toolchain. Docker builds require Docker Engine and Compose.

For prebuilt Linux amd64 Docker images, install GitHub CLI and set a dedicated read-only `GH_TOKEN` with Contents and Actions read access in root-only `/etc/netsor/updates.env` (0600). Artifacts expire after seven days. The host checks the digest before loading. Remove the token to use a local build. Never put it in bot.env.

To keep manual checks only, disable both timers. To block Telegram checks too, disable the path unit. Existing staged installs and restarts still use the separate control path.

```bash
sudo systemctl disable --now netsor-update.timer netsor-stage.timer
sudo systemctl disable --now netsor-stage.path
sudo journalctl -u netsor-update.service -u netsor-stage.service -u netsor-control.service
```

## Encrypted S3 copies

Install rclone from your system packages. Create a dedicated private S3
bucket with a lifecycle policy and a restricted credential. Run
`sudo rclone --config /etc/netsor/s3.conf config` on a private terminal.

1. Add an S3 remote called **store**. Choose the provider and region, use
   an HTTPS endpoint for compatible services and supply the bucket credentials.
2. Add a **crypt** remote called **vault** targeting
   `store:your-bucket/netsor`. Use standard filename encryption, encrypted
   directory names and a long random crypt password. Enable a separate salt.
3. Set `sudo chmod 600 /etc/netsor/s3.conf`. Store a secure offline copy of
   this configuration and keep the NETSOR master key separately. Rclone
   obscures credentials in its config file. Anyone reading it can recover them.

After each successful scheduled snapshot, systemd starts netsor-s3 only if
the config exists. It uploads archive.db followed by manifest.enc and checks
the decrypted bytes by downloading them again. Budget for outbound transfer
from the storage provider. Local rotation never deletes remote snapshots.
Inspect `journalctl -u netsor-s3.service` for errors. To upload the latest
snapshot again use `sudo systemctl start netsor-s3.service`. To stop remote
copies move the config out of /etc/netsor.

Restore on a trusted host using the same crypt configuration and the
separately preserved NETSOR key. Use a new private destination.

```bash
umask 077
rclone --config /secure/s3.conf lsf vault: --dirs-only
rclone --config /secure/s3.conf copy "vault:$SNAPSHOT" /secure/recovered
scripts/netsor-recovery verify /secure/recovered
```

Continue with offline recovery above. A remote bucket alone cannot decrypt
the archive. Choose a remote retention policy that accounts for erased data
and previous master keys.

## Bot credentials

When replacing a token through BotFather, run `sudo netsor-token` from
a private interactive terminal. The tool checks the same bot identity with
Telegram, replaces /etc/netsor/bot.env atomically and restarts the bot.
Update any separate installation .env file privately. Never post tokens
in messages, shell arguments or issue reports.
