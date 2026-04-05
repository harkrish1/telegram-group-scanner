#!/usr/bin/env python3

import argparse
import asyncio
import contextlib
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Union
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telethon import TelegramClient, events, utils


LOGGER = logging.getLogger("telegram_group_forwarder")

IGNORED_SENDER = "Group Help"
BLOCKED_WORDS = ["NA", "NA1", "NA2", "NA3", "NA4"]
BLOCKED_WORD_CASE_INSENSITIVE = True
ENABLE_BLOCKED_WORD_FILTER = True
STATUS_MESSAGE = "Hello! I am monitoring the H1B visa channel for updates."
STATUS_SCHEDULE_HOURS = (8, 12, 17)
STATUS_TIMEZONE = "America/Chicago"


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def _parse_entity_reference(value: str) -> Union[int, str]:
    value = value.strip()
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    bot_token: str
    bot_chat_id: int | None
    source_chat: Union[int, str] | None
    ignored_sender: str
    blocked_words: list[str]
    blocked_word_case_insensitive: bool
    phone_number: str | None
    session_name: str

    @classmethod
    def from_env(
        cls,
        require_source_chat: bool = True,
        require_bot_token: bool = True,
    ) -> "Settings":
        api_id_raw = _require_env("API_ID")
        try:
            api_id = int(api_id_raw)
        except ValueError as exc:
            raise ValueError("API_ID must be an integer") from exc

        phone_number = os.getenv("PHONE_NUMBER", "").strip() or None
        bot_chat_id_raw = os.getenv("BOT_CHAT_ID", "").strip()
        bot_token = _require_env("BOT_TOKEN") if require_bot_token else os.getenv("BOT_TOKEN", "").strip()
        source_chat_value = os.getenv("SOURCE_CHAT", "").strip()
        if require_source_chat:
            source_chat = _parse_entity_reference(_require_env("SOURCE_CHAT"))
        else:
            source_chat = (
                _parse_entity_reference(source_chat_value) if source_chat_value else None
            )

        return cls(
            api_id=api_id,
            api_hash=_require_env("API_HASH"),
            bot_token=bot_token,
            bot_chat_id=int(bot_chat_id_raw) if bot_chat_id_raw else None,
            source_chat=source_chat,
            ignored_sender=IGNORED_SENDER,
            blocked_words=BLOCKED_WORDS,
            blocked_word_case_insensitive=BLOCKED_WORD_CASE_INSENSITIVE,
            phone_number=phone_number,
            session_name=os.getenv("SESSION_NAME", "telegram_forwarder").strip()
            or "telegram_forwarder",
        )

    @property
    def blocked_word_pattern(self) -> re.Pattern[str] | None:
        if not self.blocked_words:
            return None

        flags = re.IGNORECASE if self.blocked_word_case_insensitive else 0
        blocked_words = sorted(
            (word.strip() for word in self.blocked_words if word.strip()),
            key=len,
            reverse=True,
        )
        if not blocked_words:
            return None

        pattern = "|".join(re.escape(word) for word in blocked_words)
        return re.compile(rf"\b(?:{pattern})\b", flags)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--list-chats",
        action="store_true",
        help="Print the dialogs visible to this account with their IDs and exit.",
    )
    parser.add_argument(
        "--send-status-now",
        action="store_true",
        help="Send the monitoring status message immediately and exit.",
    )
    return parser.parse_args()


def _normalized_sender_candidates(sender) -> set[str]:
    candidates: set[str] = set()
    if sender is None:
        return candidates

    display_name = utils.get_display_name(sender)
    if display_name:
        candidates.add(display_name.casefold().strip())

    for attr in ("username", "first_name", "last_name", "title"):
        value = getattr(sender, attr, None)
        if value:
            candidates.add(str(value).casefold().strip())

    return candidates


def _should_ignore_sender(sender, ignored_sender: str) -> bool:
    if not ignored_sender:
        return False
    ignored = ignored_sender.casefold().strip()
    return ignored in _normalized_sender_candidates(sender)


def _dialog_kind(dialog) -> str:
    if dialog.is_group:
        return "group"
    if dialog.is_channel:
        return "channel"
    if dialog.is_user:
        return "user"
    return "chat"


async def _list_chats(client: TelegramClient) -> None:
    dialogs = await client.get_dialogs()
    for dialog in dialogs:
        entity = dialog.entity
        username = getattr(entity, "username", None) or "-"
        print(f"{_dialog_kind(dialog):7} id={dialog.id:<15} username={username:<25} title={dialog.name}")


def _bot_api_request_sync(token: str, method: str, payload: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Bot API {method} failed with HTTP {exc.code}: {error_body}") from exc

    parsed = json.loads(body)
    if not parsed.get("ok"):
        raise RuntimeError(f"Bot API {method} failed: {parsed}")
    return parsed


async def _bot_api_request(token: str, method: str, payload: dict | None = None) -> dict:
    return await asyncio.to_thread(_bot_api_request_sync, token, method, payload)


async def _resolve_bot_chat_id(settings: Settings) -> int:
    if settings.bot_chat_id is not None:
        return settings.bot_chat_id

    response = await _bot_api_request(settings.bot_token, "getUpdates")
    updates = response.get("result", [])
    for update in reversed(updates):
        message = update.get("message") or update.get("edited_message")
        if not message:
            continue
        chat = message.get("chat", {})
        if chat.get("type") == "private":
            return int(chat["id"])

    raise ValueError(
        "Could not determine BOT_CHAT_ID. Send /start to your bot once, "
        "or set BOT_CHAT_ID manually in .env."
    )


async def _send_bot_message(settings: Settings, chat_id: int, text: str) -> None:
    await _bot_api_request(
        settings.bot_token,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text[:4096],
        },
    )


def _format_bot_alert(event: events.NewMessage.Event) -> str:
    message_text = (event.raw_text or "").strip()
    if not message_text:
        message_text = "[Message has no text or only unsupported media]"
    return message_text


def _next_status_time(now: datetime) -> datetime:
    candidates = []
    for hour in STATUS_SCHEDULE_HOURS:
        candidate = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        candidates.append(candidate)
    return min(candidates)


async def _run_status_scheduler(settings: Settings, bot_chat_id: int) -> None:
    timezone = ZoneInfo(STATUS_TIMEZONE)
    while True:
        now = datetime.now(timezone)
        next_run = _next_status_time(now)
        sleep_seconds = max((next_run - now).total_seconds(), 0)
        LOGGER.info("Next status message scheduled for %s", next_run.isoformat())
        await asyncio.sleep(sleep_seconds)
        try:
            await _send_bot_message(settings, bot_chat_id, STATUS_MESSAGE)
            LOGGER.info("Sent scheduled status message")
        except Exception:
            LOGGER.exception("Failed to send scheduled status message")


async def main() -> None:
    load_dotenv()
    args = _parse_args()

    settings = Settings.from_env(
        require_source_chat=not (args.list_chats or args.send_status_now),
        require_bot_token=not args.list_chats,
    )
    client = TelegramClient(settings.session_name, settings.api_id, settings.api_hash)

    if settings.phone_number:
        await client.start(phone=settings.phone_number)
    else:
        await client.start()

    if args.list_chats:
        await _list_chats(client)
        return

    bot_chat_id = await _resolve_bot_chat_id(settings)

    if args.send_status_now:
        await _send_bot_message(settings, bot_chat_id, STATUS_MESSAGE)
        LOGGER.info("Sent test status message through bot")
        return

    # Fetch dialogs once so private groups referenced by title are cached.
    await client.get_dialogs()

    if settings.source_chat is None:
        raise ValueError("SOURCE_CHAT is required unless using --list-chats or --send-status-now")

    source_chat = await client.get_input_entity(settings.source_chat)
    source_entity = await client.get_entity(source_chat)
    blocked_word_pattern = settings.blocked_word_pattern
    source_name = utils.get_display_name(source_entity) or str(settings.source_chat)
    status_task = asyncio.create_task(_run_status_scheduler(settings, bot_chat_id))

    try:
        async def handle_new_message(event: events.NewMessage.Event) -> None:
            if event.message.action:
                return

            sender = await event.get_sender()
            if _should_ignore_sender(sender, settings.ignored_sender):
                LOGGER.info("Skipped message %s from ignored sender", event.id)
                return

            text = event.raw_text or ""
            blocked_match = (
                blocked_word_pattern.search(text)
                if ENABLE_BLOCKED_WORD_FILTER and blocked_word_pattern
                else None
            )
            if blocked_match:
                LOGGER.info(
                    "Skipped message %s because it contains %r",
                    event.id,
                    blocked_match.group(0),
                )
                return

            alert_text = _format_bot_alert(event)
            await _send_bot_message(settings, bot_chat_id, alert_text)
            LOGGER.info("Forwarded and notified for message %s", event.id)

        client.add_event_handler(
            handle_new_message,
            events.NewMessage(chats=source_chat),
        )

        LOGGER.info(
            "Watching %r and sending matching messages through the bot",
            settings.source_chat,
        )
        await client.run_until_disconnected()
    finally:
        status_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await status_task


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        LOGGER.info("Stopped by user")
    except Exception:
        LOGGER.exception("Fatal error")
        raise
