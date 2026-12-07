"""Вход в аккаунт Telegram по коду: данные (API, телефон) — из account.env папки аккаунта,
код и облачный пароль вводятся руками. Запуск: python accounts/login_code.py ["<папка аккаунта>"]"""

import asyncio
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon import TelegramClient, errors

from autocash.accounts import Account, find_account, load_accounts

# Сессии пула Autocash: к их аккаунтам второй процесс не подключается (AUTH_KEY_DUPLICATED).
POOL_SESSIONS = Path(__file__).resolve().parents[2] / "secrets" / "AutoCash Secrets" / "sessions"


def in_pool(account: Account) -> bool:
    return (POOL_SESSIONS / f"{account.name}.session.enc").exists()


def choose_account() -> Account:
    if len(sys.argv) > 1:
        account = find_account(sys.argv[1])
        if in_pool(account):
            raise SystemExit(f"{account.name} — аккаунт пула Autocash, входить сюда нельзя.")
        return account
    users = [a for a in load_accounts() if a.kind == "user" and not in_pool(a)]
    if not users:
        raise SystemExit("Нет папок аккаунтов с заполненным account.env")
    for i, acc in enumerate(users, 1):
        print(f"  {i}. {acc.name}")
    choice = input("Номер аккаунта: ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(users):
        raise SystemExit("Нет такого номера")
    return users[int(choice) - 1]


async def login(account: Account) -> None:
    client = TelegramClient(account.session_path, account.api_id, account.api_hash)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"Уже авторизован: {account.name}, id {me.id}")
            return

        sent = await client.send_code_request(account.phone)
        print(f"Код отправлен в Telegram аккаунта {account.name}.")
        for _ in range(3):
            code = input("Код: ").strip().replace(" ", "")  # noqa: ASYNC250
            if not code:
                continue
            try:
                await client.sign_in(account.phone, code, phone_code_hash=sent.phone_code_hash)
                break
            except errors.PhoneCodeInvalidError:
                print("Неверный код, попробуйте ещё раз.")
            except errors.PhoneCodeExpiredError:
                raise SystemExit("Код истёк — запустите скрипт заново, придёт новый.") from None
            except errors.SessionPasswordNeededError:
                for _ in range(3):
                    password = getpass.getpass("Облачный пароль (ввод не отображается): ")
                    try:
                        await client.sign_in(password=password)
                        break
                    except errors.PasswordHashInvalidError:
                        print("Неверный пароль.")
                else:
                    raise SystemExit("Пароль не принят.") from None
                break
        else:
            raise SystemExit("Код не принят.")

        me = await client.get_me()
        print(f"Вход выполнен: {account.name}, id {me.id}. Сессия: {account.session_path}.session")
    except errors.FloodWaitError as exc:
        raise SystemExit(f"Telegram просит подождать {exc.seconds} с перед новой попыткой.") from None
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(login(choose_account()))
