# YouTube Telegram downloader bot

A Python [Telegram](https://telegram.org/) bot that searches YouTube and downloads videos (or audio) with [yt-dlp](https://github.com/yt-dlp/yt-dlp), then sends the file in chat.

## What it does

- **Search**: Send any message that is not a command, or use `/search <query>`. You get up to eight results as inline buttons.
- **Direct links**: Paste a `youtube.com/watch` or `youtu.be` URL; the bot offers a **Download this video** button.
- **Download**: Tap a result or the download button. The bot downloads with yt-dlp and replies with a video (or document) when needed.

## Requirements

| Item | Notes |
|------|--------|
| **Python** | 3.10+ recommended (3.12 used in Docker). |
| **Telegram bot token** | From [@BotFather](https://t.me/BotFather). |
| **FFmpeg** | Strongly recommended on the host. yt-dlp uses it to merge separate video+audio streams into one file. The Docker image installs FFmpeg for you. |

## Getting a bot token

1. Open Telegram and chat with [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the prompts (name and username ending in `bot`).
3. Copy the **HTTP API token** you receive.

## Configuration

Create a `.env` file in the project root (you can start from `.env.example`):

```bash
cp .env.example .env
```

Edit `.env`:

```env
TELEGRAM_BOT_TOKEN=123456789:AA...your_real_token
```

The app also reads `TELEGRAM_BOT_TOKEN` from the process environment if you prefer not to use a file.

## Run locally

```bash
cd yt-downloader-bot
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```

Install **FFmpeg** on your system if merges fail or downloads error (e.g. `apt install ffmpeg` on Debian/Ubuntu).

## Run with Docker

Build and run with Compose (expects `.env` next to `docker-compose.yml`):

```bash
docker compose up -d --build
```

View logs:

```bash
docker compose logs -f
```

Stop:

```bash
docker compose down
```

Run without Compose:

```bash
docker build -t yt-downloader-bot .
docker run --rm -e TELEGRAM_BOT_TOKEN="your_token" yt-downloader-bot
```

The image is based on `python:3.12-slim-bookworm`, includes **FFmpeg**, and runs the bot as a non-root user.

## Using the bot in Telegram

| Action | How |
|--------|-----|
| Help | `/start` |
| Search | `/search cats playing piano` **or** send `cats playing piano` as a normal message |
| Download from search | Tap one of the numbered buttons |
| Download from link | Paste a YouTube URL, then tap **Download this video** |

Search/download buttons store a short-lived token in memory. If you see “This button expired”, run the search or paste the link again.

## Limits and behavior

- **Telegram upload size**: The bot targets files under about **48 MB** so they stay within typical Bot API limits for sending video/document. Very long or high-bitrate videos may be refused or only work as a smaller/audio fallback.
- **Audio fallback**: If the main video download fails, the bot may try an **audio-only** download (e.g. m4a/webm).
- **One instance**: Download tokens are kept in process memory; do not expect them to work across multiple replicas or after a restart.

## Troubleshooting

| Problem | What to try |
|---------|----------------|
| `Set TELEGRAM_BOT_TOKEN` | Set the variable in `.env` or pass `-e TELEGRAM_BOT_TOKEN=...` to Docker. |
| Merge / format errors | Install or verify **FFmpeg** (`ffmpeg -version`). |
| “Search failed” / download errors | Update yt-dlp (`pip install -U yt-dlp` or rebuild the Docker image). YouTube changes often; keep yt-dlp current. |
| File too large | Pick shorter or lower-resolution content; the bot explains when the file still exceeds the limit. |

## Legal note

Only download content you are allowed to use, and respect YouTube’s Terms of Service and copyright. This tool is for personal or permitted use.

## Project layout

| File | Purpose |
|------|---------|
| `bot.py` | Bot logic, yt-dlp search/download |
| `requirements.txt` | Python dependencies |
| `Dockerfile` | Container image with Python + FFmpeg |
| `docker-compose.yml` | Compose service using `.env` |
| `.env.example` | Example environment variables |
