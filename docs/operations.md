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

## Interrupted work and retries

Polling keeps up to 100 updates in memory. Different chats can make progress
while one attachment downloads. Changes to settings, permissions and Business
connections wait for earlier work. Telegram is acknowledged only through the
completed prefix. A crash can replay later updates, so check the current state
before repeating a control action. A repeatedly failing first update can stall
the window. Inspect the input log and engine health before restarting.

Only one media capture runs at a time. The codec writes verified PGN parts
individually. Until all parts are ready, the encrypted input remains queued
and partial output is unavailable for delivery or restoration. Interrupted
encodes start over. ZIP and JSON payloads still require memory proportional
to the original attachment.

If Telegram refuses deletion, restore bot permissions in the archive group.
The bot warns once per affected post and retries after five minutes, then
daily. A successful deletion or a Telegram response that the message is
already missing clears the task. Old posts may require manual removal.
