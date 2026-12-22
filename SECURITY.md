# Security model

NETSOR is experimental. Use synthetic data with explicit consent. Shachofen V2 has no confirmed independent cryptographic audit. Preserve the originals and the exact codec version.

- The VPS operator and processes running as the service UID are trusted. The Unix socket enforces filesystem permissions and peer UID. A process using the same account could impersonate the owner. Never share that UID.
- Telegram sees incoming messages and requested plaintext restorations. Group members see sizes, times, record IDs and optional diagrams. Existing plaintext copies cannot be recalled.
- SQLite contains chat and author IDs, permissions, timestamps and processing state. Keep the database and backups private. Old backups may retain deleted keys.
- Use tmpfs for /run. Disable unencrypted swap and core dumps. Inspect private codec temporary directories after an abnormal shutdown. Do not store persistent secrets there.
- A Business chat may have enabled auto-delete before connection. The bot cannot observe every client setting. Use chats without timers.
- The host watcher consumes fixed maintenance requests. A compromised service UID can request restarts or activate a release already prepared by the host operator. Fresh installations also trust main for daily automatic updates and owner-triggered checks. The host builds or downloads the CI-verified revision with root privileges. Disable the update timer and staging path if this trust model is unsuitable. Protect the checkout, deployment scripts, image tags, host configuration and release directories from that UID. Only build trusted revisions.

If a token leaks, revoke it in BotFather. Run `sudo netsor-token` privately to install the replacement and restart the bot, update any separate local copy, then review account connections and access grants. Treat all database copies associated with a leaked master key as compromised. Use a separate database and new key for a fresh archive. Never overwrite the active key without a recovery plan.

Keep tokens, keys, .env files, archives, logs and memory dumps out of bug reports.
