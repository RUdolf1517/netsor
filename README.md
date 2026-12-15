# NETSOR

A personal Telegram Business archive for one account on your own Linux server. Keep message versions, restore attachments, and send encrypted chess files to a private Telegram group.

**Experimental. Use synthetic messages only.** [Shachofen V2](https://github.com/RUdolf1517/shachofen/tree/f666d2b46e13423077bd0984588ebbc6ca177dff) is an unaudited draft. Keep your originals.

## Install

Start with a trusted checkout on a systemd VPS. Have your bot token and your **personal numeric Telegram ID** ready. The installer prompts for both if there is no local `.env`.

| Choose one | Requirements | Run from the repository |
| --- | --- | --- |
| Docker | Docker Engine and Compose v2 or newer | `./scripts/vps.sh docker` |
| Native | Python 3.12, Rust 1.88+, Cairo and build tools | `./scripts/vps.sh native` |

Both paths use Git, Python 3 on the host and sudo. See [VPS setup](docs/install.md) for packages, paths and troubleshooting. No inbound port is needed.

## Connect Telegram

1. Enable account connections for the bot in @BotFather. Open the bot and send `/start`.
2. Connect it in your Telegram Business settings. Select test conversations without auto-delete.
3. Add the bot to a private archive group. Send `/destination` there and confirm in your private chat with the bot.
4. Ask each contact to open the bot and opt in. Enable the conversation in **Settings → Chats and groups**.

Choose English or Russian on the home screen. Change your preference anytime with `/language`.

## Manage the server

Open **Settings → Server** or send `/server` in your private chat. Only the owner can restart NETSOR or install a prepared update. Restarting affects both NETSOR services and leaves the VPS running.

To prepare an update from your trusted main branch, run once on the VPS:

```bash
./scripts/update.sh
```

Open `/server`, review the version, tap **Install** and confirm. NETSOR snapshots the database before switching. [Update and recovery guide](docs/operations.md)

## More

[Bot commands](docs/bot.md) · [Security](SECURITY.md) · [Development and tests](docs/development.md) · [Changelog](CHANGELOG.md)
