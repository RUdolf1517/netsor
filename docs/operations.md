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

The host accepts only a restart or the exact staged release ID. A systemd path unit watches for requests. The bot cannot pass a Git URL, choose a shell command or reboot the machine. Host scripts and service units remain root-managed. Review changes to these files separately when upgrading between deployment layouts.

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
- **Queue growing** — inspect free space, tmpfs, permissions and the engine log. Encoding runs in a single background worker.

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

The encrypted manifest authenticates the database digest and ordered PGN
hashes. Verification checks the snapshot bytes and SQLite integrity. A local
export also verifies the decoded content. Test exports regularly. SQLite
metadata is not encrypted by the snapshot tool. Old copies may restore
deleted entries and contain queued events. Restrict access and lifetime.

For automatic snapshots, create a private /etc/netsor/backup.env with the
variables above and absolute paths. Adjust the working directory and Python
path to your installation. Example systemd units:

```ini
# /etc/systemd/system/netsor-backup.service
[Unit]
Description=Verified NETSOR archive snapshot
RequiresMountsFor=/mnt/private/netsor
[Service]
Type=oneshot
UMask=0077
EnvironmentFile=/etc/netsor/backup.env
WorkingDirectory=/opt/netsor/current
ExecStart=/opt/netsor/current/.venv/bin/python -m bot.recovery backup /var/lib/netsor/archive.db /mnt/private/netsor --keep 7
```

```ini
# /etc/systemd/system/netsor-backup.timer
[Unit]
Description=Daily NETSOR backup
[Timer]
OnCalendar=daily
Persistent=true
[Install]
WantedBy=timers.target
```

Test the service once, then enable with sudo systemctl enable --now
netsor-backup.timer. Only use a dedicated directory. Rotation runs after
verification and only considers snapshot directories with a readable
manifest authenticated by this owner's current key. Copies under prior
keys need separate retention management.

## Interrupted work and retries

Telegram updates, including control messages, are encrypted and committed to
SQLite before advancing the Telegram offset. This short-lived queue can contain
events that are later excluded from the archive. Completed payloads are cleared.
Event IDs and outcomes are retained for 48 hours from receipt. Pending work
survives a restart. Independent chats can progress during one media download.
Connection changes and chat timers preserve ordering. Investigate stalled
barriers promptly. Normal archive jobs stop after five processing errors.
Permanent unavailable events are marked failed immediately. RetryAfter delays
are respected separately. The owner can inspect counts with /inbox.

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
Administrative updates, acknowledgements and cleanup remain possible.
Budget for both the next snapshot and all existing retained copies.
The optional timestamp records the last verified backup created by the CLI.
For Docker, mount the timestamp location into both environments.
A dash indicates missing data.

If a limit blocks intake, free space or raise the relevant budget and
restart after changing environment variables. Pending inbox events remain
stored. Telegram retains unacknowledged updates only for a limited time.
Archive retention still applies. The pressure flag lasts 90 seconds after
a rejected request. Inspect disk, WAL and scratch usage before retrying.
