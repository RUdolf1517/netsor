# Bot guide

Use the private chat with the bot for controls. NETSOR follows your Telegram language on first use and saves a preference per user. Select English or Russian to change it. Other Telegram languages default to English.

## Commands

| Command | Where | Effect |
| --- | --- | --- |
| `/help` | Private | Show user commands with argument hints |
| `/archive` | Private | Browse records visible to you |
| `/deleted` | Private | Filter by deleted messages |
| `/edited` | Private | Filter by edited messages |
| `/media` | Private | Show records with attachments |
| `/calendar` | Private | Pick a UTC date |
| `/history ID` | Private | Show versions using the 24-character record ID from /archive |
| `/id` | Private | Show your numeric Telegram ID |
| `/privacy` | Private | Learn about collection, withdrawal and erasure |
| `/start` | Private | Home and one-time owner activation for all available private Business chats |
| `/security` | Private | Optional six-digit PIN, permissions and owner activity log |
| `/lock` | Private | Lock PIN-protected access immediately |
| `/language` | Private | Switch English and Russian |
| `/inbox` | Owner, private | Queue outcomes and deferred deletion count |
| `/retrycleanup` | Owner, private | Retry deferred group deletions |
| `/health` | Owner, private | Database and WAL size, free disk, engine RSS and verified backup time |
| `/queue` | Owner, private | Inbox, oldest pending record, throughput, failed jobs, delivery and cleanup |
| `/diagnostics` | Owner, private | Engine version, RPC compatibility, codec and error counters |
| `/server` | Owner, private | Review versions, install a prepared update or restart NETSOR |
| `/find ID` | Private | Open an accessible record |
| `/date YYYY-MM-DD` | Private | Filter by archive date in UTC |
| `/chat ID` | Private | Filter by source chat |
| `/stop` | Private or group | Withdraw consent for that source |
| `/destination` | Archive group | Ask the owner to confirm the encrypted destination |
| `/netsor` and `/off` | Source group | Start or stop collection after administrator confirmation |
| `/agree` | Source group | Opt in as an author |
| `/days 30` | Owner, private | Set retention to 1–3650 days |
| `/threshold 2000` | Owner, private | Set Markdown threshold to 1–100000 characters |
| `/grant USER_ID CHAT_ID` | Owner, private | Allow decryption of all stored versions from one chat |
| `/revoke USER_ID CHAT_ID` | Owner, private | Remove the grant |

The bot syncs private command descriptions at startup in English and Russian. Telegram selects the menu language. Use /language for bot replies. The archive filters respect existing access rights.

Set CHAT_ID to 0 to manage the group administrator role. The role alone grants no decryption or server permissions. A group operator must also be a Telegram administrator of the group. Grant the bot sufficient visibility to verify administrators and receive ordinary group messages.

## Archive behavior

Only received [Business events](https://core.telegram.org/bots/api#update) can be archived. Missed history cannot be recovered. Group sources support new messages and edits. The Bot API has no general deletion feed for ordinary groups. The destination is excluded from sources. Changing it redirects pending deliveries.

Attachments from albums are stored separately with a common identifier. Files are limited to 45,000,000 bytes per attachment and subject to [Telegram download limits](https://core.telegram.org/bots/api#getfile). Timed and protected content with known markers is skipped. Use test chats with auto-delete disabled.

The archive group gets encrypted PGN, a record ID, time, part number and optional chess diagram. Use the button to request a private restoration from the local database. Decrypted results are sent through Telegram. Users can delete their own records. Withdrawing consent stops new collection and keeps earlier records until deletion or expiry. Shortening retention can remove existing records. Telegram may refuse to remove older group posts.

Private chats are automatically included after one owner confirmation. The owner handles notice and consent for current and future contacts. NETSOR sends nothing on the owner's behalf. A contact can opt out with /stop. Group sources still require /agree.

The optional PIN locks after five minutes of inactivity. Five incorrect attempts block verification for fifteen minutes. Telegram processes keypad interactions. Never reuse a Telegram login code. The PIN does not hide messages already sent to Telegram. Restore requests are limited to five per minute per user.
