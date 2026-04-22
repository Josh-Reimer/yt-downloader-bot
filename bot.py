"""
Telegram bot: search YouTube and download videos (yt-dlp).
Set TELEGRAM_BOT_TOKEN in .env or the environment.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import uuid
from typing import Any

import yt_dlp
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Telegram Bot API upload limit (stay slightly under)
MAX_UPLOAD_BYTES = 48 * 1024 * 1024

# Short-lived download tokens: token -> watch_url
_pending_urls: dict[str, str] = {}

YOUTUBE_URL_RE = re.compile(
    r"(https?://)?(www\.)?(youtube\.com/watch\?v=|youtu\.be/)([a-zA-Z0-9_-]{11})"
)


def _yt_search_sync(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Return list of {id, title, url} from yt-dlp search."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "noplaylist": True,
    }
    out: list[dict[str, Any]] = []
    url = f"ytsearch{limit}:{query}"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = (info or {}).get("entries") or []
    for e in entries:
        if not e:
            continue
        vid = e.get("id")
        title = e.get("title") or "Unknown"
        if not vid:
            continue
        out.append(
            {
                "id": vid,
                "title": title[:200],
                "url": f"https://www.youtube.com/watch?v={vid}",
            }
        )
    return out


def _pick_format() -> str:
    # Prefer merged mp4 under size cap; fall back to 720p/480p then best effort
    return (
        "best[filesize<48M][ext=mp4]/"
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=480]+bestaudio/"
        "best[height<=720]/"
        "bestvideo+bestaudio/best"
    )


def _download_sync(watch_url: str, out_dir: str) -> tuple[str, dict[str, Any]]:
    """Download one video; returns (path_to_file, info_dict)."""
    out_template = os.path.join(out_dir, f"{uuid.uuid4().hex}.%(ext)s")
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "merge_output_format": "mp4",
        "format": _pick_format(),
        "outtmpl": out_template,
        "retries": 2,
        "fragment_retries": 2,
    }
    last_path: str | None = None
    info_final: dict[str, Any] = {}

    def _hook(d: dict[str, Any]) -> None:
        nonlocal last_path
        if d.get("status") == "finished":
            last_path = d.get("filename")

    opts["progress_hooks"] = [_hook]

    with yt_dlp.YoutubeDL(opts) as ydl:
        info_final = ydl.extract_info(watch_url, download=True)

    if last_path and os.path.isfile(last_path):
        return last_path, info_final

    # Fallback: find largest file in out_dir
    files = [
        os.path.join(out_dir, f)
        for f in os.listdir(out_dir)
        if os.path.isfile(os.path.join(out_dir, f))
    ]
    if not files:
        raise RuntimeError("Download finished but no file was found.")
    files.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return files[0], info_final


def _download_audio_sync(watch_url: str, out_dir: str) -> tuple[str, dict[str, Any]]:
    """Prefer native m4a/webm (no FFmpeg). If FFmpeg is available, m4a extract is nicer."""
    out_template = os.path.join(out_dir, f"{uuid.uuid4().hex}.%(ext)s")
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "outtmpl": out_template,
        "retries": 2,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(watch_url, download=True)
    files = [
        os.path.join(out_dir, f)
        for f in os.listdir(out_dir)
        if os.path.isfile(os.path.join(out_dir, f))
    ]
    if not files:
        raise RuntimeError("Audio download produced no file.")
    files.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return files[0], info


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Send me **text** to search YouTube, or paste a **YouTube link**.\n\n"
        "After search, tap a result to download. "
        "Files are capped for Telegram (~48 MB); long videos may be sent as audio only.",
        parse_mode="Markdown",
    )


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = " ".join(context.args).strip() if context.args else ""
    if not q:
        await update.message.reply_text("Usage: `/search query`", parse_mode="Markdown")
        return
    await _run_search(update, context, q)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    m = YOUTUBE_URL_RE.search(text)
    if m:
        vid = m.group(4)
        url = f"https://www.youtube.com/watch?v={vid}"
        await _send_download_prompt(update, context, url)
        return
    if text.startswith("/"):
        return
    await _run_search(update, context, text)


async def _run_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE, query: str
) -> None:
    msg = update.effective_message
    await msg.chat.send_action(ChatAction.TYPING)
    try:
        results = await asyncio.to_thread(_yt_search_sync, query)
    except Exception as e:
        logger.exception("Search failed")
        await msg.reply_text(f"Search failed: {e}")
        return
    if not results:
        await msg.reply_text("No results found.")
        return
    keyboard = []
    for i, r in enumerate(results):
        label = f"{i + 1}. {r['title'][:60]}"
        if len(label) > 64:
            label = label[:61] + "…"
        token = uuid.uuid4().hex[:12]
        _pending_urls[token] = r["url"]
        keyboard.append([InlineKeyboardButton(label, callback_data=f"dl:{token}")])
    await msg.reply_text(
        f'Results for "{query[:80]}":',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def _send_download_prompt(
    update: Update, context: ContextTypes.DEFAULT_TYPE, url: str
) -> None:
    token = uuid.uuid4().hex[:12]
    _pending_urls[token] = url
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("Download this video", callback_data=f"dl:{token}")]]
    )
    await update.effective_message.reply_text(
        "Ready to download this link.",
        reply_markup=kb,
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    if not query.data.startswith("dl:"):
        await query.answer()
        return
    token = query.data.split(":", 1)[1]
    url = _pending_urls.pop(token, None)
    if not url:
        await query.answer("This button expired. Search again.", show_alert=True)
        return
    await query.answer()
    await query.message.chat.send_action(ChatAction.UPLOAD_VIDEO)
    await query.edit_message_reply_markup(reply_markup=None)

    msg = await query.message.reply_text("Downloading… This can take a minute.")

    def cleanup_paths(*paths: str) -> None:
        for p in paths:
            try:
                if p and os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass

    path: str | None = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                path, info = await asyncio.to_thread(_download_sync, url, tmp)
            except Exception as e:
                logger.warning("Video download failed, trying audio: %s", e)
                path, info = await asyncio.to_thread(_download_audio_sync, url, tmp)

            size = os.path.getsize(path)
            title = (info or {}).get("title") or "video"
            ext = os.path.splitext(path)[1].lower()

            if size > MAX_UPLOAD_BYTES:
                await msg.edit_text(
                    "Downloaded file is still too large for Telegram "
                    f"({size // (1024 * 1024)} MB). Try a shorter clip or lower resolution."
                )
                cleanup_paths(path)
                return

            with open(path, "rb") as f:
                if ext in (".mp4", ".webm", ".mkv") and size < MAX_UPLOAD_BYTES:
                    await query.message.reply_video(
                        video=f,
                        filename=os.path.basename(path),
                        caption=title[:1024],
                        supports_streaming=True,
                        read_timeout=600,
                        write_timeout=600,
                        connect_timeout=60,
                    )
                else:
                    f.seek(0)
                    await query.message.reply_document(
                        document=f,
                        filename=os.path.basename(path),
                        caption=title[:1024],
                        read_timeout=600,
                        write_timeout=600,
                        connect_timeout=60,
                    )
            cleanup_paths(path)

        await msg.delete()
    except Exception as e:
        logger.exception("Download/send failed")
        await msg.edit_text(f"Failed: {e}")


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in the environment or .env file.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^dl:"))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, on_text)
    )

    logger.info("Bot starting…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
