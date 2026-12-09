"""Botsup: the test drive from the command line (D-BOT-6) - the test player (Alex) and the bot, the artificial orders
in the group asdebug (posted by Dmitry), the scenarios and their accuracy.

    python -m autocash.bot.botsup.BS_cli say <text>                 # Alex → the bot
    python -m autocash.bot.botsup.BS_cli click <button>             # Alex presses the button of the newest message
    python -m autocash.bot.botsup.BS_cli dep <id> receipt|ok|reject # a card of a deposit in asdebug
    python -m autocash.bot.botsup.BS_cli ww <code> open|ok|paid|fail  # a card of a withdrawal in asdebug
    python -m autocash.bot.botsup.BS_cli run [name ...] [--rounds N]  # the scenarios; the accuracy at the end

Only queues rows of as1_drive (priority 10): the running Autosup 1.0 sends them through the Outbox, from the accounts
of `drive_accounts` only, into the dialog with the bot or the group asdebug only. The bot must have /bsd on for Alex
(the scenarios turn it on): the orders of the debug mode are the cards of asdebug, the regulations are short.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg

ALEX = 8052249908  # the test player
DMITRY = 8201927395  # posts the cards into asdebug
BOT = 8826131190
ASDEBUG = -5398854505  # a basic group (not a supergroup)
MEL = "5550006650"
PRIORITY = 10
DEFAULT_ENV = Path(__file__).resolve().parents[4] / "secrets" / "AutoCash Secrets" / "pg.env"


def dsn(env: Path) -> str:
    for line in env.read_text("utf-8-sig").splitlines():
        if line.startswith("AUTOCASH_PG_DSN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("AUTOCASH_PG_DSN не найден")


class Failed(Exception):
    pass


@dataclass
class Drive:
    conn: asyncpg.Connection
    log: list[str] = field(default_factory=list)
    mark: int = 0  # the outbound task the scenario starts after

    def say_(self, line: str) -> None:
        self.log.append(line)
        print(f"   {line}", flush=True)

    async def queue(self, account: int, chat: int, text: str, *, action: str = "send",
                    target: int | None = None) -> None:
        drive_id = await self.conn.fetchval(
            "INSERT INTO as1_drive (account_id, chat_id, text, action, target_msg_id, priority) "
            "VALUES ($1, $2, $3, $4, $5, $6) RETURNING id", account, chat, text, action, target, PRIORITY)
        for _ in range(60):
            row = await self.conn.fetchrow("SELECT done_at, task_id, error FROM as1_drive WHERE id = $1", drive_id)
            if row["done_at"] is not None:
                if row["error"]:
                    raise Failed(f"drive #{drive_id}: {row['error']}")
                return
            await asyncio.sleep(0.25)
        raise Failed(f"drive #{drive_id}: Autosup 1.0 не забрал строку")

    async def delivered(self, task_id: int, timeout: float = 120) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if await self.conn.fetchval("SELECT status FROM outbound_tasks WHERE id = $1", task_id) == "delivered":
                return
            await asyncio.sleep(0.25)
        raise Failed(f"задача {task_id} не доставлена")

    # ---- the player ------------------------------------------------------------------------------------------------
    async def say(self, text: str) -> None:
        self.say_(f"Alex: {text}")
        await self.queue(ALEX, BOT, text)

    async def bot_tasks(self) -> list[Any]:
        return list(await self.conn.fetch(
            "SELECT id, text, markup, status, created_at FROM outbound_tasks WHERE module IN ('bot', 'autosup_1_0') "
            "AND chat_id = $1 AND id > $2 AND action = 'send' ORDER BY id", ALEX, self.mark))

    async def wait(self, part: str, timeout: float = 60) -> Any:
        """The newest message of the bot to Alex with `part`, delivered."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for t in reversed(await self.bot_tasks()):
                if part in (t["text"] or "") and t["status"] == "delivered":
                    self.say_(f"бот: {t['text'][:90]!r}")
                    return t
            await asyncio.sleep(0.4)
        seen = [t["text"][:60] for t in await self.bot_tasks()]
        raise Failed(f"нет сообщения бота «{part}»; было: {seen}")

    async def alex_msg(self, text: str, since: Any, timeout: float = 30) -> int:
        """The message of the bot in the dialog of Alex (his own numbers) with this text, come after `since` (the
        task of the bot): an older message with the same text has other buttons - Telegram refuses the press."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            msg = await self.conn.fetchval(
                "SELECT msg_id FROM messages WHERE account_id = $1 AND chat_id = $2 AND sender_id = $2 "
                "AND text = $3 AND received_at >= $4::timestamptz - interval '2 seconds' ORDER BY msg_id DESC LIMIT 1",
                ALEX, BOT, text, since)
            if msg is not None:
                return int(msg)
            await asyncio.sleep(0.4)
        raise Failed(f"у Alex нет сообщения бота {text[:40]!r}")

    async def click(self, part: str, button: str, timeout: float = 60) -> None:
        task = await self.wait(part, timeout)
        markup = task["markup"]
        markup = json.loads(markup) if isinstance(markup, str) else markup or {}
        data = next((b["data"] for row in markup.get("inline", []) for b in row if b["text"] == button), None)
        if data is None:
            raise Failed(f"нет кнопки «{button}» под «{part}»")
        target = await self.alex_msg(task["text"], task["created_at"])
        self.say_(f"Alex жмёт «{button}»")
        await self.queue(ALEX, BOT, data, action="click", target=target)

    # ---- the orders of asdebug ------------------------------------------------------------------------------------
    async def card(self, text: str) -> None:
        await self.queue(DMITRY, ASDEBUG, text)
        task = await self.conn.fetchval("SELECT task_id FROM as1_drive WHERE account_id = $1 AND chat_id = $2 "
                                        "ORDER BY id DESC LIMIT 1", DMITRY, ASDEBUG)
        await self.delivered(int(task))
        self.say_(f"asdebug: {text.splitlines()[0]} {text.splitlines()[1] if '\n' in text else ''}")

    async def dep(self, number: int, how: str = "receipt", amount: str = "1000.00") -> None:
        receipt = (f"[ДЕПОЗИТ]\nDeposit ID: {number}\nПользователь: @alex TG: {ALEX}\nТип пользователя: USER\n"
                   f"Успешных депозитов: 🟢 1\nID: {MEL}\nСумма пополнения: {amount}\nМетод оплаты: Hermes Cash СБП")
        if how == "receipt":
            await self.card(receipt)
        elif how == "ok":
            await self.card(f"✅ Депозит принят #{number}\n💰 {amount}₽ | txn: {number}1")
        elif how == "reject":
            await self.card(f"{receipt}\n\n❌ Заявка #{number} отменена\nИнициатор: касса"
                            " · Причина: Отклонена кассиром")
        else:
            raise SystemExit(f"dep: {how}?")

    async def ww(self, code: str, how: str = "open") -> None:
        text = (f"[ВЫВОД]\nПользователь: @alex TG: {ALEX}\n\nПлатформа: 58\nID: {MEL}\nКод: {code}\n"
                f"Сумма вывода: 7 000\nМетод оплаты: СБП\nРеквизиты: 79000000000\nБанк: Яндекс банк")
        if how in ("ok", "paid"):
            text += "\n\n✅ Успех: Операция прошла успешно"
        if how == "paid":
            text += "\n💯"
        if how == "fail":
            text += "\n\n❌ Неуспех: Введен неверный код! Повторите ввод секретного кода. (код: 100586)"
        await self.card(text)

    # ---- the appeal ---------------------------------------------------------------------------------------------
    async def appeal(self) -> Any:
        return await self.conn.fetchrow("SELECT * FROM as1_appeals WHERE tg_id = $1 AND account_id = $2 "
                                        "ORDER BY id DESC LIMIT 1", ALEX, BOT)

    async def expect(self, timeout: float = 60, **want: Any) -> None:
        end = time.monotonic() + timeout
        row = None
        while time.monotonic() < end:
            row = await self.appeal()
            if row is not None and all(row[k] == v for k, v in want.items()):
                self.say_(f"обращение #{row['id']}: " + ", ".join(f"{k}={v}" for k, v in want.items()))
                return
            await asyncio.sleep(0.5)
        got = {k: row[k] for k in want} if row is not None else None
        raise Failed(f"обращение не {want}: {got}, стадия {row['stage'] if row else None}")

    async def fresh(self) -> None:
        """A new scenario: the debug appeal of Alex deleted, the menu, the mark of the messages."""
        self.mark = int(await self.conn.fetchval("SELECT coalesce(max(id), 0) FROM outbound_tasks"))
        await self.say("/bsd restart")
        await self.wait("🧪")
        await self.say("здравствуйте")
        await self.wait("Выберите, с чем помочь")

    async def menu(self, *path: str) -> None:
        part = "Выберите, с чем помочь"
        for button in path:
            await self.click(part, button)
            part = button


# ---- the scenarios --------------------------------------------------------------------------------------------------
def number() -> int:
    return random.randint(9_000_000, 9_999_999)


def code() -> str:
    return "".join(random.choice("abcdefghkmnpqrstuvwxyz23456789") for _ in range(4)).capitalize()


async def dop_lt30(d: Drive) -> None:
    n = number()
    await d.dep(n)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.click("Стандартное время обработки", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="DOP<30")


async def dop_gt30(d: Drive) -> None:
    n = number()
    await d.dep(n)
    d.say_("ждём 125 с (регламент 30 мин → 120 с)")
    await asyncio.sleep(125)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.wait("Направляю вашу заявку на ускорение")
    await d.expect(case_type="DOP>30", stage="DOP>30-HOLD")
    await d.dep(n, "ok")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо", timeout=90)
    await d.expect(status="closed", close_reason="done", case_type="DOP>30")


async def dop_credited(d: Drive) -> None:
    n = number()
    await d.dep(n)
    await d.dep(n, "ok")
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.wait(f"Депозит по заявке {n} зачислен")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо")
    await d.expect(status="closed", close_reason="done")


async def dop_rejected(d: Drive) -> None:
    n = number()
    await d.dep(n, "reject")
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.wait("Передал ваш вопрос оператору")
    await d.expect(status="operator", stage="HANDOVER")


async def dop_other_number(d: Drive) -> None:
    """«Нет» on the offered deposit: the receipt is asked; the number typed instead finds the order."""
    old, n = number(), number()
    await d.dep(old)
    await d.dep(n)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "Нет")
    await d.wait("Пришлите чек об оплате")
    await d.say(f"Заявка #{old}")
    await d.click("Стандартное время обработки", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="DOP<30")


async def ww_lt48(d: Drive) -> None:
    c = code()
    await d.ww(c, "ok")
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.click("Время ожидания зачисления - до 48 часов", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="WW<48")


async def ww_gt48(d: Drive) -> None:
    c = code()
    await d.ww(c, "ok")
    d.say_("ждём 185 с (регламент 48 ч → 180 с)")
    await asyncio.sleep(185)
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.wait("Информацию в кассу уже передали")
    await d.expect(case_type="WW>48", stage="WW>48-HOLD")
    await d.ww(c, "paid")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо", timeout=90)
    await d.expect(status="closed", close_reason="done", case_type="WW>48")


async def ww_paid(d: Drive) -> None:
    c = code()
    await d.ww(c, "paid")
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.wait(f"Вывод {c} выплачен")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо")
    await d.expect(status="closed", close_reason="done")


async def ww_open(d: Drive) -> None:
    c = code()
    await d.ww(c, "open")
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.click("Время ожидания зачисления - до 48 часов", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="WW<48")


async def ww_rejected(d: Drive) -> None:
    c = code()
    await d.ww(c, "fail")
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.wait("Передал ваш вопрос оператору")
    await d.expect(status="operator")


async def ww_code_typed(d: Drive) -> None:
    """«Нет» on the offered withdrawal: the code is asked and typed."""
    old, c = code(), code()
    await d.ww(old, "ok")
    await d.ww(c, "open")
    await d.fresh()
    await d.menu("Вопрос по выводу", "Вывод не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Нет")
    await d.wait("четырехзначный код вывода")
    await d.say(old)
    await d.click("Время ожидания зачисления - до 48 часов", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="WW<48")


async def how2dop(d: Drive) -> None:
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Как пополнить")
    await d.wait("Вот как можно пополнить")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="HOW2DOP")


async def how2ww(d: Drive) -> None:
    await d.fresh()
    await d.menu("Вопрос по выводу", "Как вывести")
    await d.wait("Для создания заявки на вывод")
    await d.click("Могу ещё чем-нибудь помочь", "Нет, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="HOW2WW")


async def more_yes(d: Drive) -> None:
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Как пополнить")
    await d.click("Могу ещё чем-нибудь помочь", "Да")
    await d.wait("Передал ваш вопрос оператору")
    await d.expect(status="operator", stage="HANDOVER")


async def operator_mid(d: Drive) -> None:
    await d.dep(number())
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Позвать оператора")
    await d.wait("Передал ваш вопрос оператору")
    await d.expect(status="operator", stage="HANDOVER", category="DOP")


async def mel_no(d: Drive) -> None:
    n = number()
    await d.dep(n)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Нет")
    await d.wait("Пришлите ваш ID")
    await d.say("5550007777")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.click("Стандартное время обработки", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="DOP<30")


async def back_nav(d: Drive) -> None:
    n = number()
    await d.dep(n)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по заявке #{n}", "« Назад")
    await d.click("Ваш ID —", "« Назад")
    await d.wait("Вопрос по депозиту")
    await d.expect(status="closed", close_reason="back")


async def general_topic(d: Drive) -> None:
    c = code()
    await d.ww(c, "ok")
    await d.fresh()
    await d.menu("Общие вопросы")
    await d.click("Какой у вас вопрос?", "Вывод")
    await d.click("Ваш ID —", "Да")
    await d.click(f"Обращаетесь по выводу {c}", "Да")
    await d.click("Время ожидания зачисления - до 48 часов", "Понятно, спасибо")
    await d.expect(status="closed", close_reason="done", case_type="WW<48")


async def typed_thanks(d: Drive) -> None:
    n = number()
    await d.dep(n)
    await d.fresh()
    await d.menu("Вопрос по депозиту", "Депозит не поступил")
    await d.say("да")
    await d.click(f"Обращаетесь по заявке #{n}", "Да")
    await d.wait("Стандартное время обработки")
    await d.say("спасибо")
    await d.expect(status="closed", close_reason="done", case_type="DOP<30")


SCENARIOS: dict[str, Callable[[Drive], Awaitable[None]]] = {
    f.__name__: f for f in (dop_lt30, dop_credited, dop_rejected, dop_other_number, ww_lt48, ww_paid, ww_open,
                            ww_rejected, ww_code_typed, how2dop, how2ww, more_yes, operator_mid, mel_no, back_nav,
                            general_topic, typed_thanks, dop_gt30, ww_gt48)}


async def prepare(d: Drive) -> None:
    """Alex sees the bot as a player, the debug mode is on with his MelID."""
    d.mark = int(await d.conn.fetchval("SELECT coalesce(max(id), 0) FROM outbound_tasks"))
    await d.say("/bot role user")
    await d.wait("Бот показан", timeout=300)  # after a restart the account reads its updates first
    await d.say("/bsd")
    await d.wait("Отладка ботсапа включена")
    await d.say(f"/bsd as {MEL}")
    await d.wait(f"MelID {MEL}")


async def run(conn: asyncpg.Connection, names: list[str], rounds: int) -> None:
    d = Drive(conn)
    await prepare(d)
    results: list[tuple[str, bool, str]] = []
    for r in range(rounds):
        for name in names or list(SCENARIOS):
            print(f"== {name} (круг {r + 1})", flush=True)
            started = time.monotonic()
            try:
                await SCENARIOS[name](d)
                results.append((name, True, f"{time.monotonic() - started:.0f} с"))
                print(f"   ✅ {name}", flush=True)
            except Exception as exc:
                results.append((name, False, f"{type(exc).__name__}: {exc}"[:300]))
                print(f"   ❌ {name}: {exc}", flush=True)
    ok = sum(1 for _, passed, _ in results if passed)
    print(f"\nИТОГ: {ok}/{len(results)} = {100 * ok / max(len(results), 1):.0f}%")
    for name, passed, note in results:
        print(f"  {'✅' if passed else '❌'} {name}: {note}")


async def main() -> None:
    p = argparse.ArgumentParser(prog="BS_cli")
    p.add_argument("--env", type=Path, default=DEFAULT_ENV)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("say").add_argument("text")
    sub.add_parser("click").add_argument("button")
    dp = sub.add_parser("dep")
    dp.add_argument("number", type=int)
    dp.add_argument("how", nargs="?", default="receipt")
    wp = sub.add_parser("ww")
    wp.add_argument("code")
    wp.add_argument("how", nargs="?", default="open")
    rp = sub.add_parser("run")
    rp.add_argument("names", nargs="*")
    rp.add_argument("--rounds", type=int, default=1)
    args = p.parse_args()
    conn = await asyncpg.connect(dsn(args.env))
    d = Drive(conn)
    try:
        if args.cmd == "say":
            await d.say(args.text)
        elif args.cmd == "click":
            await d.click("", args.button)
        elif args.cmd == "dep":
            await d.dep(args.number, args.how)
        elif args.cmd == "ww":
            await d.ww(args.code, args.how)
        else:
            await run(conn, args.names, args.rounds)
    finally:
        await conn.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
