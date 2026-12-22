# VPS setup

Use a dedicated Linux VPS with systemd, a terminal, sudo and outbound HTTPS. The examples target Ubuntu 24.04. Debian 12 works with Docker or a separate Python 3.12 installation for native mode. Use a host with enough RAM and disk for a Rust release build. Encrypted PGN can grow to more than twelve times the input size.

Fresh managed installs enable daily updates from main at 06:00 server time and owner-triggered checks. Both run trusted project build scripts as root. Read the [update requirements and controls](operations.md#automatic-staging) before installing. Native updates need Rust and Cargo available to root as well as the installing user.

## Common steps

```bash
sudo apt update
sudo apt install bash curl ca-certificates python3 util-linux tar gzip coreutils
curl -fsSL https://raw.githubusercontent.com/RUdolf1517/netsor/main/install.sh -o netsor-install.sh
less netsor-install.sh
```

Run the installer as your regular user after installing the prerequisites for your chosen mode. The script downloads the main branch archive over HTTPS and prints the commit ID. It prompts for the owner ID and bot token on the terminal, then calls sudo for deployment. The token is hidden during entry. No Git client is required. Existing .env files in your working directory are ignored.

The script uses a private temporary directory under $HOME, or $TMPDIR if set. Choose a writable filesystem that allows execution and has room for a Rust build. On normal exit or failure the directory and its temporary .env are removed. A hard shutdown may leave a .netsor-build.* directory behind. Treat it as sensitive.

Only run this installer if you trust the repository and the current main branch. The printed revision identifies the downloaded source. It is not a signature. The separate Shachofen source archive is checked against a pinned SHA-256 digest before extraction. A mismatch stops the build. For a manually reviewed NETSOR revision, use the checkout workflow below.

## Docker

Install [Docker Engine and the Compose plugin](https://docs.docker.com/engine/install/ubuntu/). Use rootful Docker with standard UID mapping. Docker Desktop, rootless Docker and non-systemd hosts are outside this installer’s scope.

```bash
sudo docker compose version
bash netsor-install.sh docker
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
bash netsor-install.sh native
sudo systemctl status netsor-engine netsor-bot
sudo journalctl -u netsor-engine -u netsor-bot -n 40 --no-pager
```

Install [Rust](https://rustup.rs/) 1.88 or newer with Cargo first. Each release has its own virtual environment, engine and pinned Shachofen CLI. The engine receives the key through systemd credentials.

## Optional checkout workflow

If you already maintain a trusted Git checkout, use `./scripts/vps.sh docker` or `./scripts/vps.sh native` from its root. To preconfigure the installation, copy .env.example to .env, set permissions to 0600 and set NETSOR_OWNER_ID and NETSOR_BOT_TOKEN as unquoted values. Otherwise the script prompts for both. The initial defaults are 30 days and 2,000 characters for Markdown. Keep secrets out of Git and terminal history.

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

Take a verified database snapshot and save the master key separately. Stop and disable the old bot and engine. Preserve /etc/netsor/master.key and /var/lib/netsor. Enter the same owner ID and token. Keep a copy of custom settings. Run the new installer once. It refuses to generate a replacement key for an existing archive. Do not run both modes against one database. For an existing managed installation use [staging](operations.md) instead.
