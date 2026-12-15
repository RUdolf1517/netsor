# VPS setup

Use a dedicated Linux VPS with systemd, a writable checkout, sudo and outbound HTTPS. The examples target Ubuntu 24.04. Debian 12 works with Docker or a separate Python 3.12 installation for native mode. Use a host with enough RAM and disk for a Rust release build. Encrypted PGN can grow to more than twelve times the input size.

## Common steps

```bash
sudo apt update
sudo apt install git ca-certificates python3 util-linux
git clone https://github.com/RUdolf1517/netsor.git
cd netsor
```

Run the installer as the checkout owner. It calls sudo for deployment. If needed, create a private configuration before installing:

```bash
umask 077
cp -n .env.example .env
chmod 600 .env
umask 022
```

Edit the file locally. Set `NETSOR_OWNER_ID` to your own numeric account ID and `NETSOR_BOT_TOKEN` to the bot token. Use unquoted values. The default retention is 30 days and the Markdown threshold is 2,000 characters. These defaults apply when creating a database. The managed installation sets runtime paths itself. Keep secrets out of Git and terminal history.

## Docker

Install [Docker Engine and the Compose plugin](https://docs.docker.com/engine/install/ubuntu/). Use rootful Docker with standard UID mapping. Docker Desktop, rootless Docker and non-systemd hosts are outside this installer’s scope.

```bash
sudo docker compose version
./scripts/vps.sh docker
sudo systemctl status netsor-docker
cd /opt/netsor/current
sudo docker compose --env-file compose.env ps
sudo docker compose --env-file compose.env logs --tail 40
```

The installer builds one local image and runs separate engine and bot containers. Only the engine mounts the key and database. The bot uses the host’s private runtime socket. Both containers run as the dedicated netsor UID with read-only filesystems. The host manages Compose and creates the socket directory at boot. The bot has no Docker socket, shell access to the host, or exposed ports. Use the installer to populate the Compose configuration before starting the stack.

## Native

```bash
sudo apt install build-essential pkg-config libcairo2 python3.12-venv
rustc --version
cargo --version
./scripts/vps.sh native
sudo systemctl status netsor-engine netsor-bot
sudo journalctl -u netsor-engine -u netsor-bot -n 40 --no-pager
```

Install [Rust](https://rustup.rs/) 1.88 or newer with Cargo first. Each release has its own virtual environment, engine and pinned Shachofen CLI. The engine receives the key through systemd credentials.

## Files and configuration

| Location | Contents |
| --- | --- |
| `/opt/netsor/releases/` | Prepared and previously installed releases |
| `/opt/netsor/current` | Active release link |
| `/etc/netsor/bot.env` | Token, owner, optional Bot API endpoint and runtime settings |
| `/etc/netsor/engine.env` | Owner, storage and initial settings |
| `/etc/netsor/master.key` | Random 32-byte master key. Back up separately |
| `/var/lib/netsor/archive.db` | SQLite index, encrypted queue and PGN files |
| `/var/lib/netsor-control/` | Host-owned release status and limited request directory |
| `/var/backups/netsor/` | Private pre-update snapshots |

The source checkout’s .env is used at initial installation. To rotate a token, edit the root-only bot.env, change any local .env copy and run `sudo netsorctl restart`. Keep the original account ID and key. Changing either prevents the existing database from opening.

Use `NETSOR_BOT_API_URL` only with a trusted [local Bot API server](https://core.telegram.org/bots/api#using-a-local-bot-api-server) offering HTTP file downloads. In Docker, localhost refers to the bot container. A custom endpoint sees your token.

## Moving from the earlier native layout

Take a verified database snapshot and save the master key separately. Stop and disable the old bot and engine. Preserve /etc/netsor/master.key and /var/lib/netsor. Use the same owner ID and configuration in .env. Run the new installer once. It refuses to generate a replacement key for an existing archive. Do not run both modes against one database. For an existing managed installation use [staging](operations.md) instead.
