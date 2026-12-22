<div align="center">

# ♞ NETSOR

**A self-hosted message archive for Telegram Business**

Recover deleted attachments and review incoming edits. Export two-sided conversations on request.<br>
Your archive group receives encrypted chess games in PGN files.

[![CI](https://github.com/RUdolf1517/netsor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/RUdolf1517/netsor/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-247865)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/development.md)
[![Rust](https://img.shields.io/badge/Rust-1.88%2B-9B462C?logo=rust&logoColor=white)](docs/development.md)
[![Docker](https://img.shields.io/badge/Docker-Compose-1769AA?logo=docker&logoColor=white)](docs/install.md#docker)

[Quick start](#quick-start) · [Connect Telegram](#connect-telegram) · [Updates](#updates) · [Bot commands](docs/bot.md) · [Privacy / Конфиденциальность](PRIVACY.md)

</div>

> [!WARNING]
> **Experimental · synthetic messages only.** [Shachofen V2](https://github.com/RUdolf1517/shachofen/tree/f666d2b46e13423077bd0984588ebbc6ca177dff) is an unaudited draft. Keep your originals.

## Quick start

Choose one command on a Linux VPS with systemd, Bash, curl, Python 3 and sudo. **No Git or repository clone required.** Have your bot token and your personal numeric Telegram ID ready.

### 🐳 Docker

Requires Docker Engine and the Compose plugin. Python and Rust build dependencies stay inside the image build.

```bash
curl -fsSL https://raw.githubusercontent.com/RUdolf1517/netsor/main/install.sh | bash -s -- docker
```

### 🐧 Native

Requires Python 3.12 with venv, Rust 1.88+, a C compiler and Cairo.

```bash
curl -fsSL https://raw.githubusercontent.com/RUdolf1517/netsor/main/install.sh | bash -s -- native
```

Both commands run code from `main` and use elevated privileges for deployment. [Review the installer](install.sh) or follow the [step-by-step VPS guide](docs/install.md) before running it.

## Connect Telegram

1. **Enable Business** in [BotFather](https://t.me/BotFather), then open your bot and send `/start`.
2. **Connect your account** in Telegram Business settings. Select test chats without auto-delete.
3. **Choose a private archive group.** Add the bot, send `/destination` there and confirm privately.
4. **Enable archiving once.** The owner confirms that contacts were notified and agreed. All available private Business chats are included automatically, including new ones. Contacts need no bot interaction. Use Settings to pause individual chats.

| In the bot | What you can do |
| --- | --- |
| 📦 **Archive** | Find deleted and edited incoming messages by date, chat or ID. Restore Markdown and media privately. |
| 🔐 **Security** | Grant or revoke decryption access per chat. Authors can delete their own records. |
| ⚙️ **Settings** | Set retention, Markdown threshold and optional chess diagrams. |
| 🌐 **Language** | Switch between English and Russian on the home screen. |

By default NETSOR ignores outgoing messages and keeps incoming messages in an encrypted 24-hour buffer. An edit preserves the available original and the new revision. A deletion preserves the latest received version. Toggle each event separately in Settings. Telegram does not identify who pressed Delete.

Enable **Full dialogs → Enable full dialogs** to retain both sides from then on. Choose **Full dialogs → select a chat** to see known gaps, incoming and outgoing counts, versions, attachments, size and dates. **Get file** delivers a Markdown file or ZIP with attachments. See [storage limits and retention](docs/bot.md#storage).

Only messages received before deletion can be recovered. Telegram does not provide a general deletion feed for ordinary groups. View-once and self-destructing content are excluded.

**Find a message** with **Archive → Search**, add private tags or star important records. Enable text indexing in Settings for new records. Use `/dialogs` to export full conversations as Markdown, JSON or HTML. See the [bot guide](docs/bot.md#find-and-organize-archived-messages).

**Protect your archive.** Fresh installations schedule seven rotating daily snapshots. Keep a second copy off the VPS and store the key separately. See [backup and recovery](docs/operations.md#scheduled-backups).

**Quick access** · `/edited` for changes · `/deleted` for deletions · `/media` for photos, video notes, voice notes and files.

Local archives use compact encrypted Shachofen V2 records. NETSOR renders PGN files for delivery to the archive group. [Encrypted S3 copies](docs/operations.md#encrypted-s3-copies) are optional.

## Updates

Fresh managed installs [check and install updates](docs/operations.md#automatic-staging) daily at **06:00 server time**. This trusts the maintainers of `main` with host access. The timer checks for successful CI on the exact revision. Automatic installation briefly stops capture, snapshots SQLite and attempts rollback if startup fails.

**Existing managed VPS** — enable both modes once with the following command. It updates root-owned host tools and runs the first automatic check immediately. Review the [prerequisites and opt-out](docs/operations.md#automatic-staging) first.

```bash
curl -fsSL https://raw.githubusercontent.com/RUdolf1517/netsor/main/install.sh | bash -s -- enable-updates
```

**Manual check** — the owner can send `/update` or tap **Server → Check for updates**. Confirm the displayed release to install immediately. The daily timer runs independently.

Prepare the latest version on the VPS while the current one keeps running:

```bash
curl -fsSL https://raw.githubusercontent.com/RUdolf1517/netsor/main/install.sh | bash -s -- update
```

Open **Settings → Server** or send `/server`. Review the version, tap **Install** and confirm. NETSOR snapshots SQLite before switching. The owner can also restart both services here without rebooting the VPS.

---

[Installation](docs/install.md) · [Operations & recovery](docs/operations.md) · [Security](SECURITY.md) · [Development](docs/development.md) · [Changelog](CHANGELOG.md)
