# Changelog

## 0.1.0-alpha.6

- Protect active Telegram sends from manual retry for ten minutes. Match receipts to individual attempts (#18).
- Validate legacy V2 PGN with the codec before publication and isolate damaged parts (#19).
- Queue late documents and previews for cleanup after erasure (#20).
- Upgrade bot and engine together. Legacy delivery requires the bundled netsor-v2 helper.

## 0.1.0-alpha.5

- Track incoming edits separately from deletions. Use /edited and /media.
- Restore native photos, voice notes, video notes and documents.
- Store compact V2 records, render PGN for delivery and retain legacy recovery.
- Stage verified CI builds, support encrypted remote backups and provide a local token replacement command.

## 0.1.0-alpha.1

- Telegram Business sources, opt-in group messages and per-chat permissions.
- Encrypted SQLite queue, Shachofen V2 PGN, Markdown and media restoration.
- Native systemd and Docker Compose installations with staged updates and database snapshots.
- Owner-only service controls, restart confirmation and automatic startup rollback.
- Persistent Russian and English interface preferences.
