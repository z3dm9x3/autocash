"""The bot into the pool (D-BOT-2): log in by the token of the bot .env and write its encrypted session file.

    python -m autocash.bot.BOT_login --sessions "<sessions dir>"

API ID / HASH - from the .env (BOT_API_ID / BOT_API_HASH) or an account of the pool (BOT_config.load_credentials).
The file `bot_<TGID> <username>.session.enc` in the watched directory adds the bot to the running pool. Nothing secret
is printed. Only one process may use the token: stop any other bot on it first.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from telethon import TelegramClient
from telethon.sessions import StringSession

from autocash.bot.BOT_config import BotConfig, load_credentials
from autocash.core.pool.sessions import SessionData, load_key, write_session


async def login(cfg: BotConfig) -> SessionData:
    creds = load_credentials(cfg)
    client = TelegramClient(StringSession(), creds.api_id, creds.api_hash, flood_sleep_threshold=0)
    await client.start(bot_token=creds.token)
    try:
        me = await client.get_me()
        name = f"bot_{me.id} {me.username or 'bot'}"
        print(f"Вход выполнен: @{me.username}, id {me.id}")
        return SessionData(name=name, kind="bot", api_id=creds.api_id, api_hash=creds.api_hash,
                           session=StringSession.save(client.session), bot_token=creds.token)
    finally:
        await client.disconnect()  # never log_out: the session goes on in the pool


def main() -> None:
    parser = argparse.ArgumentParser(description="Autocash: бот Autosup в пул")
    parser.add_argument("--sessions", type=Path, required=True, help="каталог зашифрованных сессий пула")
    parser.add_argument("--env", default=BotConfig().env_file, help="файл .env бота")
    args = parser.parse_args()
    key = load_key()
    data = asyncio.run(login(BotConfig(env_file=args.env)))
    print(f"Сессия записана: {write_session(args.sessions, data, key)}")


if __name__ == "__main__":
    main()
