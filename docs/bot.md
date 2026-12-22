# Bot guide

Use the private chat with the bot for controls. NETSOR follows your Telegram language on first use and saves a preference per user. Select English or Russian to change it. Other Telegram languages default to English.

## Commands

The private menu has four commands in English and Russian. On startup NETSOR replaces the default, English and Russian command lists for all private chats, including any custom entries in those lists.

| Command | Action |
| --- | --- |
| `/start` | Open your dashboard, see your Telegram ID and choose a language |
| `/archive` | Browse, filter and search records available to you |
| `/help` | Open guides to records, search and access |
| `/privacy` | Read the [privacy policy](../PRIVACY.md), stop collection or confirm erasure |

Private `/stop` remains available for urgent withdrawal even when locked. To manage a PIN or lock access, open **Security** if eligible. Select **Archive → By record or chat ID** to open a record or filter by chat. Use **Date** for the UTC calendar and open a record for **Version history**. Owner shortcuts and group commands remain available.

### Owner and group controls

| Command | Where | Effect |
| --- | --- | --- |
| `/inbox` | Owner, private | Inspect stuck events and confirm retries for failed incoming deletion notifications |
| `/retrycleanup` | Owner, private | Retry deferred group deletions |
| `/health` | Owner, private | Database and WAL size, free disk, engine RSS and verified backup time |
| `/queue` | Owner, private | Inbox, oldest pending record, throughput, failed jobs, delivery and cleanup |
| `/diagnostics` | Owner, private | Engine version, RPC compatibility, codec and error counters |
| `/server` or `/status` | Owner, private | Review versions, install a prepared update or restart NETSOR |
| `/update` | Owner, private | Check main, prepare a verified build and offer installation |
| `/stop` | Private or group | Withdraw consent for that source |
| `/destination` | Archive group | Ask the owner to confirm the encrypted destination |
| `/netsor` and `/off` | Source group | Legacy group source settings |
| `/agree` | Source group | Opt in as an author |
| `/days 30` | Owner, private | Set retention to 1–3650 days |
| `/threshold 2000` | Owner, private | Set Markdown threshold to 1–100000 characters |
| `/grant USER_ID CHAT_ID` | Owner, private | Allow decryption of archived records from one chat |
| `/revoke USER_ID CHAT_ID` | Owner, private | Remove the grant |

Set CHAT_ID to 0 to manage the group administrator role. The role alone grants no decryption or server permissions. A group operator must also be a Telegram administrator of the group. Grant the bot sufficient visibility to verify administrators and receive ordinary group messages.

## Archive behavior

Only received [Business events](https://core.telegram.org/bots/api#update) can be archived. Missed history cannot be recovered. Capture is limited to private Business chats. Legacy group controls do not enable message capture. The Bot API has no general deletion feed for ordinary groups. The destination is excluded from sources. Changing it redirects pending deliveries.

Attachments from albums are stored separately with a common identifier. Files are limited to 45,000,000 bytes per attachment and subject to [Telegram download limits](https://core.telegram.org/bots/api#getfile). Timed and protected content with known markers is skipped. Use test chats with auto-delete disabled.

The archive group gets encrypted PGN, a record ID, time, part number and optional chess diagram. Use the button to request a private restoration from the local database. Decrypted results are sent through Telegram. Users can delete their own records. Withdrawing consent stops new collection and keeps earlier records until deletion or expiry. Shortening retention can remove existing records. Telegram may refuse to remove older group posts.

Private chats are automatically included after one owner confirmation. The owner handles notice and consent for current and future contacts. NETSOR sends nothing on the owner's behalf. A contact can opt out with /stop. Group sources still require /agree.

The optional PIN locks after five minutes of inactivity. Five incorrect attempts block verification for fifteen minutes. Telegram processes keypad interactions. Never reuse a Telegram login code. The PIN does not hide messages already sent to Telegram. Restore requests are limited to five per minute per user.

## Storage

Default capture ignores outgoing messages. Each eligible incoming message occupies a temporary AES-GCM encrypted slot for up to 24 hours after receipt or the latest edit. A deletion event within that window promotes the latest version to the Shachofen V2 archive. The sender is known but the deleting party is unknown. Unconfirmed legacy captures expire with the buffer. Existing backups have their own lifetime.

**Full dialogs → Enable full dialogs** switches on retention of both sides and edits for all enabled private chats. Confirm consent for this scope first. Switching off stops new full captures. Saved versions expire under the configured retention policy. The owner can use **Full dialogs → select a chat → Get file** to receive one decrypted Markdown transcript or ZIP with media in the private bot chat. The file is assembled on demand in receipt order, up to 49,000,000 bytes. There is no history import. Full-dialog records stay encrypted locally with AES-GCM. Incoming deletion and edit events follow their respective settings. The archive group receives encrypted V2 PGN files.

This single-owner installation has one destination. Without a destination each ordinary private chat has 50 MiB for encrypted payloads and wrapped keys, including temporary data. Administrators are exempt. Setting a destination removes this limit installation-wide. Local copies remain necessary for recovery. SQLite indexes, reusable pages, WAL, snapshots and working memory are outside this quota. New records over quota are rejected. If encrypted data exceeds quota, the encrypted original stays queued for hourly retry until space becomes available or retention expires.

In full dialogs an eligible attachment that exceeds 45,000,000 bytes, is disabled by settings or is permanently unavailable from Telegram leaves its caption and an explicit missing-media marker. JSON uses `missing_media` with `oversize`, `disabled` or `unavailable`. Protected, disappearing and unauthorized messages remain excluded. Transient network errors remain queued. This change cannot reconstruct messages already lost.

Private `/stop` takes effect when the engine commits the update. The owner can use private `/inbox`, `/queue`, `/health`, `/diagnostics` and `/server` while a download is stalled. Settings, group controls and callbacks retain queue order.

The poller retries unexpected handler errors up to five times before skipping the event. The receiver retains the Telegram offset until encrypted inbox storage succeeds. A six-minute progress timeout lets Docker or systemd restart the poller. This cannot recover updates that have expired on Telegram.

## Dialog coverage

Open **Full dialogs** as the owner. Each row shows the number of distinct retained messages and the last receipt date. Open a row to see incoming and outgoing totals, messages marked deleted, versions, stored attachments across all versions, receipt dates in UTC and whether recording is paused.

- 🟠 At least one retained version has an unavailable edit or a missing attachment. A file can be disabled, oversized or unavailable from Telegram.
- ⚪ Some older versions lack attachment checks. NETSOR does not decrypt old conversations to reconstruct them.
- 🟢 No known gaps in the retained versions. Telegram provides no total for unseen events. Messages never delivered, rejected before storage, expired or erased cannot be counted. Message ID gaps are not evidence of loss.

The report groups revisions by connection, chat and message ID. Size sums the saved message bundles before encryption, including metadata. The fraction beside size counts measured versions out of retained versions. This differs from disk usage and export size. On old archives the first receipt may reflect the last event timestamp available at migration.

## Find and organize archived messages

- **Settings → Text search** enables encrypted local indexing for future messages. Turn it off to remove the index. It does not backfill older records. Search covers deleted and edited incoming records the caller may decrypt.
- Open **Archive → Search** and send `invoice` within two minutes to match a substring of the original text, filename or one of your tags. Searches inspect up to 500 records per page. Continue with **Next**. Query text is sent through Telegram and is held in bot memory for pagination for up to two minutes.
- Open a record to toggle its star. Use **Favorites** to see your stars. Tap **Tag** on a readable record and send a label within two minutes. Send a single minus to clear it. Tags work without text indexing.
- The owner can open an album item and choose **Get album**. The ZIP contains available deleted items from that chat and album, sorted by Telegram date and message ID in the transcript. Older releases did not index album membership. Missing messages cannot be inferred. **Compare versions** includes retained versions from edit tracking or full capture.

## Export and privacy

Open `/dialogs` and select a chat. **Format and dates** shows a command for that chat. For example, `/export 123 json 2026-01-01 2026-01-31` exports records dated within January, inclusive, using UTC receipt timestamps. Later edits and deletions do not move earlier versions between ranges. For records predating migration 21, the last stored timestamp serves as the receipt time. Choose `html`, `json` or `md`. The output includes text changes between versions and local links to available attachments. The owner must confirm delivery. For a large dialog choose shorter ranges. Decrypted files delivered through Telegram can persist beyond local retention.

**Settings → Approve new chats** starts future chats paused. Open **Choose chats** to enable them individually. This does not change existing sources and never overrides a withdrawal. The calendar next to a chat sets an independent retention period. Select **Use default** to restore the global setting.

Use `/grant USER CHAT 24` to authorize reading for 24 hours (1–8760 hours). Omitting the duration gives ongoing access. Only the owner can issue grants. Chat 0 is for administration and does not accept a duration. Access is checked again after decoding.

Select **Privacy → Erase my messages** and confirm to remove your own messages across active records, dialogs, buffers and associated search data. It also removes your stars and tags. Use `/stop` first to stop future capture. A group post may remain until Telegram permits cleanup. Backups have independent lifetimes.

**Edits** and **Deletions** are independent settings. Edits are enabled by
default. The first received edit archives the preceding version if still
buffered and the incoming revision. Further edits add revisions. A deletion
moves the latest revision to Deleted. Each version is delivered once.
Outgoing edits are only retained in full dialogs. Telegram cannot supply
a missed original. Photos, voice notes, video notes and documents must
finish downloading before they disappear. Native previews may be re-encoded
by Telegram. NETSOR retains the original downloaded bytes in the archive.
