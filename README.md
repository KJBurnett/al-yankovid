# Al YankoVid - Video Bot for Signal, Rocket.Chat, and Discord 🪗🎭

A whacky chat bot that listens for `Yank {url}` commands or `@mentions`, downloads the video using `yt-dlp`, optimizes it for mobile with `ffmpeg`, and pops it back into the chat with a "Weird Al" inspired quip!

## Features
- **Fast Downloading**: Uses `yt-dlp` to pull from almost any site.
- **iOS Optimized**: Automatically encodes with `+faststart` and `yuv420p` for instant play on mobile.
- **Auto-Cleanup**: Keeps your space clean by purging temp files.
- **Archive System**: Remembers what it yanked to save bandwidth.
- **Personality**: Over 50 whacky quips and 30+ custom download acknowledgments.
- **Resilient**: Auto-restarts if the Signal daemon crashes.

## Prerequisites
- **Java 25+** (Signal only): Required for current `signal-cli` releases (e.g., `v0.14.2`).
- **FFmpeg**: Required for video optimization.
- **Python 3.11+**: For the bot logic.

## Choosing your chats

Each chat has its own switch. Use any combination, with at least one on.

| Chat | Setting | Default | Setup |
|---|---|---|---|
| Signal | `SIGNAL_ENABLED` | `true` | [Signal-cli Setup](#4-signal-cli-setup-important) |
| Rocket.Chat | `ROCKETCHAT_ENABLED` | `false` | [Rocket.Chat](#rocketchat-optional) |
| Discord | `DISCORD_ENABLED` | `false` | [Discord](#discord-optional) |

With `SIGNAL_ENABLED=false`, Al needs no phone number, Java, or `signal-cli`, so skip setup steps 3 and 4. For example, Discord only:

```bash
docker run -d --name al-yankovid --restart unless-stopped \
  -e SIGNAL_ENABLED=false \
  -e DISCORD_ENABLED=true \
  -e DISCORD_BOT_TOKEN \
  -e DISCORD_ALLOWED_USER_IDS=123456789012345678 \
  -v ./data:/app/data -v ./archive:/app/archive -v ./logs:/app/logs \
  ghcr.io/kjburnett/al-yankovid:latest
```

`-e DISCORD_BOT_TOKEN` with no value passes the token from your shell, which keeps it out of the command.

Updating from an older version needs no changes: Signal stays on unless you turn it off.

## Setup

### 1. Repository Configuration
1.  **Clone the repo**.
2.  **Create your Environment File**:
    - Copy `.env.example` to `.env`.
    - Fill in your `BOT_NUMBER` (use a dedicated Google Voice number!).
    - Update `JAVA_HOME` with the path to your Java installation.

### 2. Python Dependencies
```powershell
# Windows
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# Mac / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Signal-cli Installation
1.  **Download**: Get the latest `signal-cli-x.xx.x.tar.gz` from the [official releases](https://github.com/AsamK/signal-cli/releases).
2.  **Extract**: Extract the `.tar.gz` file into the repository root. You should see a folder like `signal-cli-<version>`.
3.  **Configure**: Set `SIGNAL_CLI_PATH` in `.env` to match your installed version (for example `./signal-cli-<version>/bin/signal-cli.bat`).

### 4. Signal-cli Setup (Important!)
Al requires a separate Signal number. **Do not use your own number.**
1.  **Register a Number**: Use a Google Voice number or a burner.
2.  **Registering via CLI**:
    ```powershell
    # Register (replace +1234567890 with your bot's number)
    .\signal-cli-<version>\bin\signal-cli.bat -u +1234567890 register
    
    # Verify (enter the code sent to your phone)
    .\signal-cli-<version>\bin\signal-cli.bat -u +1234567890 verify CODE
    ```
3.  **Set a Profile Name**:
    ```powershell
    .\signal-cli-<version>\bin\signal-cli.bat -u +1234567890 updateProfile --name "Al YankoVid"
    ```

### Docker signal-cli behavior
- The Docker image resolves `SIGNAL_CLI_VERSION=latest` at build time by default.
- On every container start, `entrypoint.sh` also auto-updates `signal-cli` to the
  latest release (set `SIGNAL_CLI_AUTO_UPDATE=false` to disable). This keeps the
  bot working when Signal makes server-side changes that require a newer
  `signal-cli`; if the update check fails (e.g. no network), the existing version
  is kept and startup continues.
- A weekly scheduled GitHub Actions build also rebuilds the image so a freshly
  pulled image ships the latest `signal-cli`.
- The Docker image installs **Temurin JRE 25** by default to satisfy current `signal-cli` requirements.
- You can pin a specific version when building:
  ```bash
  docker build --build-arg SIGNAL_CLI_VERSION=0.13.26 -t al-yankovid:custom .
  ```
- If logs show a likely signal-cli compatibility failure, refresh and recreate:
  ```bash
  docker compose pull
  docker compose up -d --force-recreate
  ```

## Usage

### Starting the Bot
- **Windows**: Double-click `run.bat`.
- **Mac / Linux**: Run `./run.sh` (ensure it's executable: `chmod +x run.sh`).

### Stopping the Bot
Simply press **`Ctrl+C`** in the terminal window. This works on Windows, Mac, and Linux. Al will gracefully wind down his accordion and clean up his processes.

### Commands
-   **Manual**: Send `Yank {url}` in a DM or Group where the bot is a member.
-   **Mention**: Just tag `@Al YankoVid` followed by a `{url}` in a group chat.
-   **About / version**: Send `about` or `version` in a DM, or use a real bot mention followed by either command in a group. Both aliases show the running version, known Git commit and public build URL, available dependency versions, and [release notes](CHANGELOG.md).
-   **Help**: Send `help` in a DM or after a real bot mention to see the command list. These commands work on Signal, Rocket.Chat, and Discord.
-   **Greetings**: Say "Hi Al" or "How are you Al?" to see his whacky responses!

### After downtime
When Al comes back online, he looks for Yanks he never finished and for requests people sent while he was away. In each chat that has any, he announces his return with a joke, lists the waiting URLs, and Yanks them. Chats with nothing waiting get no message.

- Only messages that would normally trigger a Yank count. Other links in the chat are left alone.
- On Rocket.Chat and Discord, the first start with this feature only sets the starting point, so older messages are never Yanked.
- On Discord, Al needs the **Read Message History** permission, and Discord does not keep `/yank` commands sent while he is offline.
- This is tracked in `data/backlog.json`.

## Rocket.Chat (optional)

Al can serve a second front-end protocol — Rocket.Chat — in the same process, using the same archive, stats, and downloader pipeline.

### 1. Create a dedicated bot account on your RC server

Log in as an admin, go to **Administration → Users**, and create a user with the username `al-yankovid`. Give it **Send Messages** and **Upload Files** permissions (the default User role is fine for public/DM rooms; add it to private groups manually as needed).

### 2. Set environment variables

Add the following to your `.env` (never commit this file):

```
ROCKETCHAT_ENABLED=true
ROCKETCHAT_URL=https://your-rocketchat-server.com
ROCKETCHAT_USERNAME=al-yankovid
ROCKETCHAT_PASSWORD=<bot account password>
ROCKETCHAT_BOT_USERNAME=al-yankovid
```

### 3. Verify startup

Start the bot normally (`./run.sh`, `run.bat`, or `docker compose up`). Look for these log lines:

```
Rocket.Chat manager started.
Max upload size from RC: <N> MB
```

### 4. Trigger words and commands

The RC front-end mirrors Signal exactly:

| Context | Trigger |
|---|---|
| DM | Any URL (no keyword required) |
| Channel / group | `@al-yankovid <url>` or `Yank <url>` or `Yoink <url>` |
| Stats | `Al, stats` (or `@al-yankovid stats`) |
| Sites | `Al, sites` (or `@al-yankovid sites`) |
| Delete | `Al delete <url>` |

Multi-URL batches work the same as on Signal: list several URLs in one message for a batch ack and a summary when all are done.

### 5. Signal-only deploys are unaffected

`ROCKETCHAT_ENABLED` defaults to `false`. If it is not set (or set to `false`), the RC manager is never started and the bot behaves exactly as before.

## Discord (optional)

Al can run as a Discord bot, alone or alongside Signal and Rocket.Chat.

### 1. Create the Discord app

In the [Developer Portal](https://discord.com/developers/applications):

1. Create an application, open **Bot**, and reset the token to get one. Treat it like a password.
2. On the same page, turn on **Message Content Intent** if you want `Yank <url>` to work without a mention.
3. Under **Installation**, enable **User Install** and **Guild Install**. Give User Install the `applications.commands` scope. Give Guild Install `applications.commands` and `bot`, with these permissions: View Channels, Send Messages, Send Messages in Threads, Attach Files, Read Message History (used to find requests made while Al was offline).
4. Open the install link twice: once to add Al to your server, and once to add him to your own account. The second one makes `/yank` work in DMs with friends.

To find your user ID, turn on **Developer Mode** in Discord's advanced settings, then right-click your name and choose **Copy User ID**.

### 2. Set environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DISCORD_ENABLED` | `false` | Turns the Discord bot on |
| `DISCORD_BOT_TOKEN` | empty | Bot token (never commit it) |
| `DISCORD_ALLOWED_USER_IDS` | empty | Comma-separated user IDs that may use the bot anywhere, including DMs |
| `DISCORD_ALLOWED_SERVER_IDS` | empty | Comma-separated server IDs where every member may use the bot, in that server only |
| `DISCORD_MESSAGE_CONTENT` | `false` | React to `Yank <url>` without a mention. Needs Message Content Intent |

If both ID lists are empty, nobody can use the bot.

Restart the bot and look for `Discord connected as ...` in the log. That line also lists the ID of each server the bot is in. A wrong token or missing intent is logged and stops only the Discord side.

### 3. Use it

| Where | How |
|---|---|
| Server | `@al-yankovid <url>`, `/yank <url>`, or `Yank <url>` with message content on |
| DM with the bot | Just send the URL |
| DM or group DM with friends | `/yank <url>`; Al never joins the chat or reads its messages |

- Archived videos cannot be deleted from Discord.
- Discord stops accepting `/yank` replies after 15 minutes. If a job takes longer, Al posts in the channel when he is a member there. In DMs with friends he cannot, but the video is archived, so running `/yank` again is quick.

## Upload limits and smaller copies

The archive always keeps the full-quality video. If it is over a chat's upload limit (20 MB on Discord without boosts), Al makes a smaller copy and sends that instead. The copy is saved in the same folder with its size in the name, such as `clip.18mb.mp4`, listed under `delivery_copies` in `metadata.json`, and reused next time.

Long videos cannot look decent in 20 MB. Past roughly 7 minutes, Al archives the video and says why he is not sending it.

---

## Structure
-   `bot.py`: Main entry point and message router (starts whichever chats are enabled).
-   `transports.py`: `YankRequest`, the per-chat reply contexts, `parse_command`.
-   `commands.py`: Carries out parsed commands for every chat.
-   `backlog.py`: Remembers unfinished requests and the time last online, to catch up after downtime.
-   `discord_manager.py`: Discord listener, `/yank` command, and sender.
-   `delivery.py` / `delivery_copies.py`: Make, record, and reuse smaller copies for low upload limits.
-   `rocket_chat_manager.py`: Rocket.Chat DDP WebSocket listener and REST sender.
-   `signal_manager.py`: Handles the Signal JSON-RPC daemon.
-   `video_handler.py`: Logic for downloading and FFmpeg optimization.
-   `personality.py`: The brains behind the quips and polka-tastic attitude!
-   `config.py`: Loads settings from `.env`.

## Docker Images

Al YankoVid is published to the GitHub Container Registry (GHCR) and updated automatically on every push to `main`.

| Tag | Image | When it updates |
|---|---|---|
| `stable` | `ghcr.io/kjburnett/al-yankovid:stable` | Only when a versioned release is tagged (e.g. `v1.0.1`) |
| `latest` | `ghcr.io/kjburnett/al-yankovid:latest` | Every merge to `main` |
| `v1.0.1` | `ghcr.io/kjburnett/al-yankovid:v1.0.1` | Pinned to a specific release |

**Recommendation**: Use `:stable`. It only updates when a release is intentionally cut, so you won't be caught off guard by work-in-progress changes from `main`. Use `:latest` at your own risk — it always reflects the bleeding edge.

### Updating your container (unRAID)

Once your container is configured with a GHCR image, updating is one click: **Docker → al-yankovid → Update Container**. No tarballs, no manual steps.

### Signal Registration From unRAID Server

Run registration directly from the unRAID server terminal so container and account state are always in sync:

```bash
# Check which account data exists
docker exec -it al-yankovid signal-cli --config /app/data listAccounts
docker exec -it al-yankovid signal-cli --config /app/data/signal-cli listAccounts

# Register and verify (use the same config path for both)
docker exec -it al-yankovid signal-cli --config /app/data/signal-cli -u +16014365901 register
docker exec -it al-yankovid signal-cli --config /app/data/signal-cli -u +16014365901 verify <CODE>

# Restart after successful verify
docker restart al-yankovid
```

Startup logs now print candidate config paths and selected path, plus step-by-step recovery commands when an account is not registered.

---

## Migration & Deployment Notes (unRAID)

This repository was migrated to an unRAID container during development. Key actions and commands used during the migration are recorded here so you can reproduce the same setup.

Important: never commit runtime registration files or archives to the repository. The project .gitignore already excludes `data/` and `archive/`, but always verify before pushing.

1) Prepare host shares on unRAID
- Copy your existing `archive/` to a safe host path (example: `/mnt/user/drivepool/Containers/al-yankovid/archive`).
- Place the signal-cli runtime config (the `signal-cli` folder containing `data/`, `accounts.json`, `attachments/`, etc.) into your host `data` share (e.g., `/mnt/user/appdata/al-yankovid/data/signal-cli`).
- Ensure permissions: chown the host folders to the user you will run the container as (or use root):

```bash
# Example (run on unRAID host)
sudo chown -R 1000:1000 /mnt/user/appdata/al-yankovid
sudo chown -R 1000:1000 /mnt/user/drivepool/Containers/al-yankovid/archive
```

2) Transfer image to unRAID (alternative to building on host)
- Save locally-built image:

```bash
# On your build machine
docker save -o al-yankovid.tar al-yankovid:latest
# Copy al-yankovid.tar to your unRAID server (SCP, SMB, or move it to a share)
```

- Load on unRAID:

```bash
# On unRAID host
docker load -i /path/to/al-yankovid.tar
```

3) Run on unRAID (example)

```bash
docker run -d --name al-yankovid --restart unless-stopped \
  -e BOT_NUMBER='+16014365901' \
  -e SIGNAL_CLI_CONFIG_DIR=/app/data \
  -e SIGNAL_CLI_PATH=/opt/signal-cli/bin/signal-cli \
  -e JAVA_HOME=/opt/java \
  -e PUID=0 -e PGID=0 -e TZ='America/Los_Angeles' \
  -v /mnt/user/appdata/al-yankovid/data:/app/data:rw \
  -v /mnt/user/drivepool/Containers/al-yankovid/archive:/app/archive:rw \
  -v /mnt/user/appdata/al-yankovid/logs:/app/logs:rw \
  al-yankovid:latest
```

After start: verify with `docker logs -f al-yankovid` and ensure the bot reports "Signal-cli daemon started, waiting for messages".

4) Pushing code changes (recommended workflow)
- Create a branch for your changes using the convention `user/kjburnett/{featurename}`:

```bash
git checkout -b user/kjburnett/my-feature
# Make changes, then:
git add .
git commit -m "Description of changes"
git push origin user/kjburnett/my-feature
# Open a Pull Request on GitHub and merge to main
```

Merging to `main` automatically builds and publishes `:latest` via GitHub Actions.

- **Cutting a stable release**: Once `main` is in a good state, tag it with a version number. This updates both `:stable` and the pinned version tag (e.g. `:1.0.1`):

```bash
git checkout main && git pull
git tag "v$(cat VERSION)"
git push origin "v$(cat VERSION)"
```

That's it — GitHub Actions picks up the tag push and handles the rest.

5) Final checklist before merging
- Verify `.gitignore` excludes `data/`, `archive/`, `.env` and any local-only artifacts.
- Run `git status` and `git diff` to ensure no credentials or registration files are present.
- Merge your branch to `main`, then (optionally) build and push an image tagged from `main` to your registry.

If you'd like, I can add a GitHub Actions workflow to build and optionally push images to Docker Hub on merge to `main` (keep in mind secrets for Docker Hub must be configured in GitHub).
