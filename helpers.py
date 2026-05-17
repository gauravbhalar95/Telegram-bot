"""
helpers.py — Shared utilities
==============================
All shared functions live here so NO other file needs to import from each other.
This completely prevents circular import errors.
"""

from telegram import Bot, Message


def detect_type(msg: Message) -> str:
    if msg.text:       return "text"
    if msg.photo:      return "photo"
    if msg.video:      return "video"
    if msg.document:   return "document"
    if msg.audio:      return "audio"
    if msg.voice:      return "voice"
    if msg.sticker:    return "sticker"
    if msg.animation:  return "animation"
    if msg.poll:       return "poll"
    return "other"


async def send_message(bot: Bot, msg: Message, chat_id: int, text: str):
    """
    Send a message to chat_id preserving its media type,
    with the provided text as caption or message body.
    """
    caption = text[:1024]
    full    = text[:4096]

    if msg.photo:
        await bot.send_photo(
            chat_id=chat_id, photo=msg.photo[-1].file_id, caption=caption
        )
    elif msg.video:
        await bot.send_video(
            chat_id=chat_id, video=msg.video.file_id, caption=caption
        )
    elif msg.document:
        await bot.send_document(
            chat_id=chat_id, document=msg.document.file_id, caption=caption
        )
    elif msg.audio:
        await bot.send_audio(
            chat_id=chat_id, audio=msg.audio.file_id, caption=caption
        )
    elif msg.animation:
        await bot.send_animation(
            chat_id=chat_id, animation=msg.animation.file_id, caption=caption
        )
    else:
        await bot.send_message(
            chat_id=chat_id, text=full, disable_web_page_preview=False
        )