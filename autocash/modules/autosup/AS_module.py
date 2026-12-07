"""AS: Autosup - the player's ID in private dialogs (AS_readme.md, D-AS-1..7).

Called by the protocols of Role Manager, works in the background, private dialogs only:
- contact.first (a person wrote for the first time ever): wait `grace_s` (60 s) from the first
  message; an ID sent in that time (in the first message too) is taken and pinned; no ID -> ask
  "Здравствуйте! Пришлите ваш ID";
- contact.second (a person not in the base who has a history with the account): look for the ID
  in the history of the dialog; found -> take it; not found -> as the first contact (the same 60 s,
  then the request), the dialog is marked "second";
- while Autosup waits, the next message of the user with an ID (AS_ids) ends it: the player is
  written (the pair TGID - MelID goes to the graph of players, players_store.add_link) and the message is
  pinned. An ID written with spaces is sent back normalized by Autosup, and that message is pinned.
- /as on | off | ? (Admin, Dev; only in a group with the role tech): the switch of Autosup.
- the ticket system (TS, D-TS-1): Autosup is the side that talks to players. Every private message of a
  player (not of the staff) is handed to TS (`TS_api.receive`); the results of TS come back as the
  protocols appeal.deposit | appeal.withdrawal | appeal.unknown, and Autosup writes each to the group `logs`.
  This does not depend on /as on|off (that switch is about writing to players).
- working hours of each account (AS_accounts, D-AS-8): out of them a player (not staff) gets only the away
  reply, once per non-working period; the ID is still taken and pinned, tickets go on; "Пришлите ваш ID" is
  not sent. The schedules are read at start and when an account is added to the running pool
  (the protocol pool.account_added).
Every write to Telegram is an Outbox task (send, pin); nothing is written to Telegram directly.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.commands.rights import can_run, deny
from autocash.core.directory import COMMAND_ROLE
from autocash.core.directory import STAFF as directory_staff
from autocash.core.outbox.OBX_tasks import OutboundDraft
from autocash.core.pool.pool import ACCOUNT_ADDED
from autocash.core.record import MessageRecord
from autocash.core.trace.codes import Reason, Status
from autocash.modules.api import Context, Event, Module, Services
from autocash.modules.autosup import AS_accounts, AS_greet
from autocash.modules.autosup.AS_accounts import Schedule, ScheduleError
from autocash.modules.autosup.AS_check import Check
from autocash.modules.autosup.AS_flow import CATEGORY_RU, Flow
from autocash.modules.autosup.AS_ids import FoundId, find_id
from autocash.modules.autosup.AS_open import Opening
from autocash.modules.players import players_store
from autocash.modules.role_manager.RM_module import SERVICE_USERS
from autocash.modules.ticket_system import TS_api, TS_ticket

log = logging.getLogger(__name__)

PREFIX = "AS"
NAME = "autosup"
SWITCH_ROLE = "tech"  # /as works only in a group with this role (customer, 2026-11-18)
SWITCH_ROLES = ("admin", "dev")  # who switches an account on and off (customer 2026-12-03)
STAFF = directory_staff  # roles whose private messages are not tickets
PLAYER_ROLES = ("guest", "user", "user_vip")  # the only roles Autosup answers (customer, 2026-12-01)
BOT_ROLES = ("bot", "kassa_bot")  # sender roles of bots (Telegram's flag; defaults.senders)


class ASConfig(BaseModel):
    # The texts to the player carry no greeting: it is put as the first line when it is due (AS_greet, D-AS-12).
    ask_text: str = "Пришлите ваш ID"
    greetings: list[str] = ["Здравствуйте!", "{daypart}"]  # one at random; {daypart}: Доброе утро / день / вечер
    greeting_idle_hours: float = 5.0  # a greeting again after this long without a message of the account
    # The CA ticket (AS_open, D-AS-13): an appeal written in the non-working hours.
    default_enabled: bool = False  # an account without a switch of its own (D-AS-18); tests turn it on
    ca_ask_text: str = "Здравствуйте!\nВопрос актуален?"
    # Answers that close it (the whole answer, or two of them: «нет, спасибо»); any other goes on as a C-ticket.
    # OPEN-QUESTION: more answers (knowledge/open_questions.md, CA-тикет).
    ca_close_answers: list[str] = ["нет", "неа", "не актуально", "неактуально", "не актуален", "уже не актуально",
                                   "спасибо", "спс", "благодарю", "уже не надо", "не надо", "не нужно", "решили",
                                   "решено", "вопрос решен", "разобрались", "все пришло", "уже пришло", "пришло",
                                   "все хорошо", "все ок", "ок спасибо", "уже нет", "нет уже", "закрыт", "закрыто",
                                   "вопрос закрыт", "уже решили", "решили уже", "уже решено", "уже не нужно",
                                   "не нужно уже", "уже не надо", "не актуален уже", "уже неактуально"]
    ca_closed_text: str = ("AS: обращение #{id} (CA) — игрок {player} ответил «{answer}»: вопрос не актуален, "
                           "обращение закрыто")
    ca_timeout_text: str = ("AS: обращение #{id} (CA) — игрок {player} не ответил, актуален ли вопрос, за {hours} "
                            "рабочих ч · статус CE-timeout")
    grace_s: float = 60.0  # from the first message: an ID sent in this time is taken without asking
    wait_days: float = 7.0  # waiting for the ID stops after this
    history_messages: int = 500  # contact.second: how deep the history of the dialog is read
    history_days: float = 180.0
    # The record in `logs` of the case of an appeal (D-TS-3, D-TS-10). Fields: {id} {category} {player} {account}
    # {trigger}.
    appeal_log_text: str = ("TS: обращение #{id} — {category} · игрок {player} · аккаунт {account} · "
                            "триггер: {trigger}")
    accounts_dir: str = "accounts"  # folders of the accounts with account.yaml (AS_accounts)
    # The flow of a problem (AS_flow, D-AS-14). OPEN-QUESTION: the texts of every stage (knowledge/open_questions.md,
    # «Тексты автосапа по стадиям и кейсам»): these are drafts.
    open_wait_s: float = 15.0  # silence from the first message: the player says what the question is
    open_ask_id_d_text: str = "Пришлите ваш ID, чтобы решить ваш вопрос с депозитом"
    open_ask_id_ww_text: str = "Пришлите ваш ID, чтобы решить ваш вопрос с выводом"
    ww_code_text: str = "Пришлите ваш четырехзначный код вывода"
    ww_date_text: str = "Не нашли заявку. Уточните, какого числа вы создавали заявку на вывод?"
    d_receipt_text: str = "Пришлите чек об оплате в формате PDF"  # only a PDF (customer 2026-12-02)
    d_amount_text: str = "Уточните, на какую сумму вы создавали заявку?"
    d_date_text: str = "Не нашли заявку. Уточните, какого числа вы создавали заявку на пополнение?"
    ww_confirm_text: str = "По этой заявке обращаетесь?"
    ww_reaction: str = "👀"
    yes_answers: list[str] = ["да", "ага", "угу", "она", "эта", "по этой", "верно", "так точно", "да эта", "да она",
                              "+", "yes"]
    no_answers: list[str] = ["нет", "неа", "не она", "не эта", "не по этой", "другая", "no"]
    ww_term_hours: float = 48.0  # a withdrawal: the term from its ✅ (customer 2026-12-02: 48 h)
    # The map of the ticket (D-AS-15): the decision of a withdrawal the player confirmed (orders_match).
    ww_solved_text: str = "Успешно зачислено вам на карту, проверьте"  # after the receipts
    # The templates of the support (the file «Web L0» of the group cash oper, 2026-12-03): [часть], [48час].
    ww_wait_partial_text: str = "Вывод может приходить частями, все в порядке. Ожидайте пожалуйста остатка выплаты"
    ww_wait_text: str = "Ваша заявка на вывод находится в обработке. Время ожидания зачисления - до 48 часов"
    ww_hold_text: str = ("Информацию в кассу уже передали, с нашей стороны делаем всё, чтобы ускорить выплату. "
                         "Ожидайте, вернусь с ответом\nУ вас остались вопросы?")
    ww_hold_reaction: str = "👀"  # on the card of the withdrawal in the WW group of the kassa
    ww_hold_priority: int = 8  # the Outbox: 1 the highest, 10 the lowest
    more_after_minutes: float = 5.0  # the decision, then the silence of the player -> the extra question
    # The extra question: the first is sent by Autosup; any of them written by the operator moves the ticket to F-more.
    more_texts: list[str] = ["Могу ещё чем-нибудь помочь?", "У вас остались вопросы?"]
    more_silence_hours: float = 2.0  # no answer to the extra question -> the appeal is closed (done), no farewell
    # The farewells: written by the operator -> F-bye, the appeal is closed (done). Autosup sends one at random later.
    bye_texts: list[str] = ["Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь",
                            "Обращайтесь при необходимости, на связи"]
    d_term_minutes: float = 30.0  # a deposit: the regulation - credited within 30 min of its receipt
    # The consultations (D-AS-16). OPEN-QUESTION: the factage texts of the customer come later; these are drafts.
    # The templates of the support (the file «Web L0», 2026-12-03): [30мин], [выпол], [инструк].
    d_wait_text: str = ("Ваша операция на данный момент обрабатывается, скоро будет выполнена. Стандартное время "
                        "обработки от 1 до 30 минут")  # no ✅, less than 25 min from the receipt
    d_solved_text: str = "Ваша операция на данный момент выполнена, спасибо за ожидание"  # the deposit has ✅
    ww_how_text: str = (        "Для создания заявки на вывод:\n"
        "1. На сайте перейдите в раздел «Выводы» и выберите метод CБП TG.\n"
        "2. Укажите город (в большинстве случаев — Москва) и выберите ту же кассу, через которую ранее "
        "производилось пополнение.\n"
        "3. Введите сумму и подтвердите операцию с помощью кода подтверждения из SMS.\n"
        "4. После создания заявки в личном кабинете (в разделе Запросы на вывод) она будет на модерации. "
        "Примерно через 15 минут станет доступна кнопка «Получить код».\n"
        "5. Нажмите на неё и скопируйте код вывода.\n"
        "6. В боте @mbkassa_rucash_bot нажмите кнопку «Вывести», выберите ту же кассу, что и на сайте (вы ее "
        "можете увидеть в сообщение с кодом на сайте), и введите 4-х буквенный код вывода")  # «как вывести?»
    # «Как вывести»: a phrase of these in the appeal, no code and none of `problem_markers` (compared normalized).
    how_patterns: list[str] = ["как вывести", "как сделать вывод", "как сделать вывести", "как выводить",
                               "как оформить вывод", "как создать вывод", "как создать заявку на вывод",
                               "как сделать заявку на вывод", "как снять", "как вывод", "как получить выигрыш",
                               "как забрать выигрыш", "куда вводить реквизиты", "куда писать реквизиты",
                               "как вывести деньги", "как вывести средства", "как выводятся"]
    problem_markers: list[str] = ["не приш", "не пришл", "не поступ", "не получ", "не зачисл", "не выплат",
                                  "где мои", "где деньги", "до сих пор", "так и нет", "жду", "ожида", "задерж",
                                  "уже прошло", "не вывел", "не выводит", "не выводится", "отклон", "отмен"]
    # The answers after a decision that end the question: the farewell, the appeal is closed (done).
    done_answers: list[str] = ["нет", "неа", "нет спасибо", "спасибо", "спс", "благодарю", "спасибо большое",
                               "ок", "окей", "ok", "хорошо", "понял", "поняла", "понятно", "ясно", "ладно",
                               "отлично", "супер", "пришло", "все пришло", "получил", "получила", "все", "всё",
                               "вопросов нет", "больше нет", "нет вопросов", "жду", "ожидаю", "буду ждать",
                               "благодарю вас", "спасибо вам", "👍", "+"]
    # The order not found by the code, the receipt or the hints: ask the amount and the date (customer 2026-12-03:
    # off for now - the operator gets the appeal, D-AS-25).
    ask_amount_date: bool = False
    # A deposit found without a card with the receipt: confirmed by text (D-AS-27); the kassa - orders_kassas.kassa.
    d_confirm_kassa_text: str = "Ваша заявка №{deposit} на {amount} ₽ от {date} в кассе {kassa} — по ней обращаетесь?"
    d_confirm_text: str = "Ваша заявка №{deposit} на {amount} ₽ от {date} — по ней обращаетесь?"
    recent_deposit_hours: float = 2.0  # no receipt: the only deposit of the player in these hours is offered
    receipt_window_hours: float = 3.0  # a PDF of the player and the receipt of his deposit in the bot (D-AS-24)
    # The deposit not found by the receipt (D-AS-26): the candidates of `candidate_days` (not final, refused,
    # cancelled by the 15 minutes of the payment, credited in the last `success_hours`), the text of the PDF; else
    # the number of the order from the bot is asked.
    candidate_days: float = 30.0
    success_hours: float = 2.0
    d_number_text: str = ("Перешлите, пожалуйста, сообщение с номером заявки из бота @mbkassa_rucash_bot "
                          "(«Заявка #…»)")
    # The operator's phrases move the appeal (D-AS-16): a phrase anywhere in his message, any case and punctuation.
    work_texts: list[str] = ["взяли в работу", "уже работаем по вашему обращению", "работаем по вашему обращению",
                             "в работе заявка", "заявка в работе", "передали в работу"]
    hold_texts: list[str] = ["запросили информацию у кассы", "направили обращение кассе", "направили запрос в кассу",
                             "информацию в кассу уже передали", "передали информацию в кассу", "уточняем у кассы",
                             "запросили у кассы"]
    solved_texts: list[str] = ["успешно зачислено", "депозит зачислен", "средства зачислены", "баланс пополнен",
                               "стандартное время", "стандатное время"]
    # Депозит 30+ (D-AS-17): no ✅ and no ❌ this long after the receipt card -> stuck.
    d_stuck_minutes: float = 25.0
    d_stuck_text: str = "Ускорим ваше зачисление"
    d_credited_text: str = "Успешно зачислено"  # the watched deposit got ✅
    # To the DOP group of the kassa, an answer to the receipt card; the @cashiers of the kassa go before (none known:
    # no line). Fields: {deposit} {mel}.
    d_kassa_text: str = "Проверьте заявку {deposit}\n{mel}"
    # Records in the group with the role ts. Fields: {id} {kassa} {deposit} {minutes} {after} {player}.
    d_stuck_log_text: str = ("касса {kassa} · депозит {deposit} завис: от чека {minutes} мин — запросили кассира "
                             "· игрок {player}")
    d_credited_log_text: str = ("касса {kassa} · депозит {deposit} зачислен через {minutes} мин после чека, через "
                                "{after} мин после запроса кассиру · игрок {player}")
    reply_wait_s: float = 15.0  # every answer waits for this much silence of the player (customer 2026-12-02)
    # The timers of the silence (customer 2026-12-02, D-AS-17): asked (ID, code, receipt, «эта заявка?») and silent
    # -> «закрыто игнором»; it opens again when he writes within `final_hours`, then it is closed for good.
    silence_hours: float = 2.0
    final_hours: float = 24.0
    no_type_hours: float = 6.0  # no category (deposit / withdrawal) this long -> cancelled
    ww_wait_hours: float = 6.0  # WORKING hours the CA question «Вопрос актуален?» waits (customer, 2026-11-25)
    # Records in `logs`. Fields: {id} {category} {player} {what}.
    flow_log_text: str = "AS: обращение #{id} ({category}) — {what} · игрок {player}"
    # «проверяю заявку» (AS_check, D-AS-11): the operator's message in the dialog, any case.
    check_trigger: str = "проверяю заявку"
    type_ask_text: str = "Какой у вас вопрос?"  # no category of the appeal (D-AS-22)
    # The operator writes exactly this in a private dialog: Autosup takes this chat (D-AS-21, customer 2026-12-03) -
    # the player's messages since the last message of the account (at most `start_hours` back) become the appeal,
    # handled by the flow; the account must have Autosup on.
    start_texts: list[str] = ["Добрый день"]
    start_hours: float = 24.0
    start_stuck_minutes: float = 30.0  # an appeal started so and not moving (C, R-open) this long -> logs
    # To the WW group, an answer to the card, when no deposit was given the requisites. Fields: {code} {mel} {cashiers}.
    check_need_text: str = "Нужны чеки {code}\n{mel}\n{cashiers}"
    # Records in `logs`. Fields: {code} {id} {player} {made} {kassa} {deposits} {paid} {amount} {note} / {stage} /
    # {reason} / {deposit} {chat}.
    check_log_text: str = ("AS: тикет {code} {made} (обращение #{id}, вывод) · игрок {player} · касса {kassa} · "
                           "депозиты: {deposits} · выплачено {paid} из {amount}{note}")
    check_skip_text: str = ("AS: «проверяю заявку» — обращение #{id}, заявка {code} не сопоставляется: {reason} · "
                            "игрок {player}")
    check_refused_text: str = ("AS: «проверяю заявку» — у игрока {player} нет обращения по выводу с пересланной "
                               "заявкой ({stage})")
    check_noaccess_text: str = ("AS: тикет {code} — чек депозита {deposit} не переслан: ни один аккаунт не "
                                "может взять его из группы {chat} (нет и через bufferbox)")


class AutosupModule(Module):
    name: ClassVar[str] = NAME
    protocols: ClassVar[list[str]] = ["contact.first", "contact.second", *TS_api.PROTOCOLS, ACCOUNT_ADDED,
                                      TS_ticket.PROOF_PROTOCOL]
    private_dialogs: ClassVar[bool] = True
    subscriptions: ClassVar[list[str]] = ["command.as"]
    commands: ClassVar[list[str]] = ["as"]
    config_model: ClassVar[type[BaseModel] | None] = ASConfig
    migrations: ClassVar[Path | None] = Path(__file__).parent / "AS_migrations"
    periodic_s: ClassVar[float | None] = 1.0  # the 5 s of an opening, the 60 s grace, the 7 days of waiting
    timeout_s: ClassVar[float] = 120.0  # contact.second reads the history through the limiter

    def __init__(self) -> None:
        # The switch /as on|off of every account (as_account_settings, D-AS-18); an account without a row takes
        # `default_enabled` (off): a new account of the pool does nothing till an admin writes /as on.
        self.switch: dict[int, bool] = {}
        self.schedules: dict[int, Schedule] = {}  # account -> working hours (D-AS-8); missing: the default
        self.flow = Flow(self)  # the flow of a problem: deposit or withdrawal (D-AS-14)
        self.opening = Opening(self)  # the opening of a ticket: greeting, ID, type (D-AS-10)
        self.check = Check(self)  # «проверяю заявку»: the ticket of the withdrawal (D-AS-11)

    def on(self, account_id: int) -> bool:
        """Autosup works on this account (/as on); an account without a row: `default_enabled`."""
        return self.switch.get(account_id, self.cfg().default_enabled)

    @property
    def enabled(self) -> bool:
        """Autosup works on some account (a coarse gate of the background work; the accounts are checked one by one)."""
        return self.cfg().default_enabled or any(self.switch.values())

    @property
    def svc(self) -> Services:
        assert self.services is not None, "the module is not bound to the App"
        return self.services

    def cfg(self) -> ASConfig:
        mod = self.svc.runtime().config.modules.get(NAME)
        return ASConfig.model_validate(mod.config if mod is not None else {})

    async def start(self) -> None:
        if await self.svc.db.pool.fetchval("SELECT to_regclass('players_links') IS NULL"):
            # The player of an ID is written to the graph of the module players (D-PLAYERS-3).
            raise RuntimeError("Autosup needs the module players: add `players: {}` to `modules` of the configuration")
        self.switch = {int(r["account_id"]): bool(r["enabled"]) for r in await self.svc.db.pool.fetch(
            "SELECT account_id, enabled FROM as_account_settings")}
        log.info("AS: Autosup by accounts: %s; default %s", self.switch or "no rows",
                 "on" if self.cfg().default_enabled else "off")
        for account_id in AS_accounts.account_ids(Path(self.cfg().accounts_dir)):
            self._read_schedule(account_id)

    # ---- working hours of the accounts (D-AS-8) ----------------------------------------------------
    def schedule(self, account_id: int) -> Schedule:
        return self.schedules.get(account_id, AS_accounts.DEFAULT)

    def _read_schedule(self, account_id: int) -> tuple[Schedule, str]:
        """Read account.yaml of the account; a broken file keeps the default and is reported to logs."""
        try:
            schedule, path = AS_accounts.load(Path(self.cfg().accounts_dir), account_id)
        except ScheduleError as exc:
            self.schedules.pop(account_id, None)
            self.svc.notify(as_card(f"{PREFIX}: параметры аккаунта {account_id} не прочитаны — {exc}; "
                            f"расписание по умолчанию: {AS_accounts.DEFAULT.describe()}", logcard.ERROR))
            return AS_accounts.DEFAULT, "по умолчанию: файл с ошибкой"
        self.schedules[account_id] = schedule
        note = "" if path is not None else "по умолчанию: нет файла account.yaml"
        log.info("AS: account %s works %s%s", account_id, schedule.describe(), f" ({note})" if note else "")
        return schedule, note

    async def _account_added(self, account_id: int, data: dict[str, Any]) -> None:
        schedule, note = self._read_schedule(account_id)
        name = data.get("name") or account_id
        self.svc.notify(logcard.card("AS", f"Аккаунт добавлен в пул — {name}", logcard.RESTART)
                        .row("аккаунт", logcard.User(account_id))
                        .row("часы работы", schedule.describe() + (f" ({note})" if note else "")))

    def person(self, tg_id: int, sender_role: str | None = None) -> bool:
        """A player Autosup talks to: a user with the role guest or user - not staff, not a bot (Telegram's flag, a
        bot of the kassas), not a service account (D-AS-12)."""
        rt = self.svc.runtime()
        directory = rt.directory
        if tg_id in SERVICE_USERS or tg_id in rt.config.defaults.senders or tg_id in directory.bots:
            return False
        if sender_role in BOT_ROLES:
            return False
        return directory.user_role(tg_id) in PLAYER_ROLES

    # ---- protocols (D-RM-12) ---------------------------------------------------------------------
    async def on_protocol(self, protocol: str, subject: int, data: dict[str, Any]) -> None:
        if protocol == ACCOUNT_ADDED:
            await self._account_added(subject, data)
            return
        if protocol == TS_ticket.PROOF_PROTOCOL:
            await self.check.on_proof(data)  # a proof of a ticket of a withdrawal: the published ticket shows it
            return
        if protocol in TS_api.PROTOCOLS:
            await self._appeal_log(subject, data)
            await self.opening.on_typed(subject, data.get("category"))
            return
        account_id, chat_id = int(data["account_id"]), int(data["chat_id"])
        if chat_id != subject or not self.on(account_id):
            return  # private dialogs only; switched off: nothing
        # The first contact works only for a person the system sees for the first time and who has NO PlayerID
        # (D-AS-10, customer 2026-11-28); staff never. The second contact (an old dialog) is not a protocol of its
        # own any more: no search of the history; a person new to the system is a first contact either way (our
        # own away reply may already be in the dialog and make RM call it "second").
        role = await self.svc.db.pool.fetchval("SELECT sender_role FROM messages WHERE trace_id = $1::uuid LIMIT 1",
                                               data["trace_id"]) if data.get("trace_id") else None
        if not self.person(subject, role):
            return  # staff, a bot (D-AS-12)
        if await players_store.player_of(self.svc.db.pool, "tg", subject) is not None:
            return
        await self._grace(subject, account_id, protocol.removeprefix("contact."), data.get("trace_id"))

    async def _grace(self, tg_id: int, account_id: int, contact: str, trace_id: Any) -> None:
        """Wait grace_s from the first message: the user may send the ID without being asked (D-AS-6)."""
        cfg = self.cfg()
        pool = self.svc.db.pool
        first = await pool.fetchval("SELECT msg_date FROM messages WHERE trace_id = $1::uuid", trace_id) \
            if trace_id else None
        start = first or datetime.now(UTC) - timedelta(seconds=5)
        await pool.execute(
            "INSERT INTO as_dialogs (tg_id, account_id, contact, state, contact_at, ask_at, expires_at) "
            "VALUES ($1, $2, $3, 'grace', $4::timestamptz, $4::timestamptz + make_interval(secs => $5::float8), "
            "now() + make_interval(secs => $6::float8)) ON CONFLICT (tg_id) DO NOTHING",
            tg_id, account_id, contact, start, cfg.grace_s, cfg.wait_days * 86400)

    async def _ask(self, tg_id: int, account_id: int) -> None:
        cfg = self.cfg()
        if self.opening.asked_id(await self.opening.state_of(tg_id, account_id)):
            # The opening of the ticket has asked the ID (or has it): the first contact does not ask again.
            await self.svc.db.pool.execute("UPDATE as_dialogs SET state = 'awaiting_id', asked_at = now(), "
                                           "updated_at = now() WHERE tg_id = $1 AND state = 'grace'", tg_id)
            return
        changed = await self.svc.db.pool.fetchval(
            "UPDATE as_dialogs SET state = 'awaiting_id', asked_at = now(), updated_at = now() "
            "WHERE tg_id = $1 AND state = 'grace' RETURNING tg_id", tg_id)
        if changed is None:
            return  # the ID came meanwhile, or the request is queued already
        await self.to_player(tg_id, account_id, OutboundDraft(
            chat_id=tg_id, text=cfg.ask_text, rule="ask_id", kind="client_reply", via_account=account_id,
            dedup_key=f"{NAME}:ask:{tg_id}"))

    async def to_player(self, tg_id: int, account_id: int, draft: OutboundDraft, *, greet: bool = True,
                        only_greeting: bool = False) -> None:
        """A write to the player: out of the working hours it waits for the start of the working time (Outbox
        not_before); a text gets the greeting as its first line when one is due, a forward is preceded by the
        greeting alone (AS_greet, D-AS-12). `only_greeting`: the draft is the greeting itself - sent only when due.
        The key of the draft keeps it once."""
        cfg = self.cfg()
        if draft.action in ("send", "forward"):
            draft.read_after = True  # the dialog is read up to Autosup's message (D-OBX-12, customer 2026-12-03)
        now = datetime.now(UTC)
        opens = self.schedule(account_id).next_open(now)
        at = opens if opens is not None and opens > now else now
        if at > now:
            draft.not_before_s = (at - now).total_seconds()
        if greet and draft.action in ("send", "forward") and draft.dedup_key and not await self.svc.db.pool.fetchval(
                "SELECT 1 FROM outbound_tasks WHERE dedup_key = $1", draft.dedup_key):
            last = await AS_greet.last_out(self.svc.db.pool, tg_id, account_id)
            if not AS_greet.needed(last, at, cfg.greeting_idle_hours):
                if only_greeting:
                    return
            else:
                hello = AS_greet.pick(at, cfg.greetings)
                if draft.action == "send":
                    draft.text = f"{hello}\n{draft.text}" if draft.text else hello
                else:
                    await self._outbox(OutboundDraft(
                        chat_id=tg_id, text=hello, rule="greeting", kind=draft.kind, via_account=account_id,
                        not_before_s=draft.not_before_s, dedup_key=f"{draft.dedup_key}:greeting"))
        await self._outbox(draft)

    async def _search_history(self, account_id: int, tg_id: int) -> tuple[int, FoundId] | None:
        """The ID in the user's own earlier messages of the dialog (contact.second, D-AS-3)."""
        cfg = self.cfg()
        read = self.svc.read_dialog
        if read is None:
            return None
        since = datetime.now(UTC) - timedelta(days=cfg.history_days)
        try:
            events = await read(account_id, tg_id, since, cfg.history_messages)
        except Exception:
            log.warning("AS: history of %s via %s is not read", tg_id, account_id, exc_info=True)
            return None
        return self._one_id([(ev.msg_id, ev.text) for ev in events if ev.sender_id == tg_id], tg_id)

    @staticmethod
    def _one_id(messages: list[tuple[int, str]], tg_id: int) -> tuple[int, FoundId] | None:
        found: dict[str, tuple[int, FoundId]] = {}
        for msg_id, text in messages:
            fid = find_id(text)
            if fid is not None:
                found.setdefault(fid.mel_id, (msg_id, fid))
        if len(found) != 1:
            if found:
                log.info("AS: %s sent %d different IDs: none is taken", tg_id, len(found))
            return None
        return next(iter(found.values()))

    def _typed_by_operator(self, rec: MessageRecord) -> bool:
        """A plain message the operator typed from the pool account in a private dialog."""
        return (rec.chat_id > 0 and rec.origin == "human" and rec.sender_id == rec.account_id and rec.event == "new"
                and rec.source != "backfill" and bool(rec.text))

    # ---- events: private messages and /as ----------------------------------------------------------
    async def handle(self, event: Event, ctx: Context) -> None:
        rec = event.record
        if event.msg_type == "command.as":
            await self._command(event, ctx)
            return
        ts_on = TS_api.config(self.svc.runtime()) is not None
        if ts_on and self._typed_by_operator(rec):
            await self.svc.db.pool.execute(
                "UPDATE as_openings o SET operator_at = coalesce(o.operator_at, now()) FROM ts_appeals a "
                "WHERE a.id = o.appeal_id AND a.tg_id = $1 AND a.account_id = $2 AND a.is_open", rec.chat_id,
                rec.account_id)
        if self.check.is_trigger(rec):
            if self.on(rec.account_id):
                await self.check.run(rec.chat_id, rec.account_id, rec.msg_id)  # «проверяю заявку» (D-AS-11)
            return
        if self._typed_by_operator(rec):
            if self.on(rec.account_id):
                if (rec.text or "").strip() in self.cfg().start_texts:
                    await self._operator_start(rec)  # «Добрый день»: Autosup takes this chat (D-AS-21)
                    return
                # a template of the map (D-AS-15)
                await self.flow.on_operator(rec.chat_id, rec.account_id, rec.msg_id, rec.text or "")
            return
        if rec.chat_id <= 0 or rec.sender_id != rec.chat_id or rec.origin != "external" or rec.event != "new":
            return
        if self.on(rec.account_id):
            await self._new_question(rec)
        taken = await self._to_ts(rec)  # the away reply is the submodule AW (D-AS-19), not Autosup
        # Every answer waits for `reply_wait_s` of silence of the player (customer 2026-12-02): the message waits in
        # as_pending, the opening of the appeal waits as long from his last message.
        cfg = self.cfg()
        at = datetime.fromtimestamp(rec.msg_date, UTC)
        await self.svc.db.pool.execute(
            "INSERT INTO as_pending (tg_id, account_id, msg_id, msg_date, text, taken) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING",
            int(rec.sender_id or 0), rec.account_id, rec.msg_id, at, rec.text, taken)
        if ts_on:
            await self.svc.db.pool.execute(
                "UPDATE as_openings o SET check_at = greatest(o.check_at, "
                "$2::timestamptz + make_interval(secs => $3::float8)) FROM ts_appeals a "
                "WHERE a.id = o.appeal_id AND a.tg_id = $1 AND a.account_id = $4 AND a.is_open AND o.state = 'wait'",
                int(rec.sender_id or 0), at, max(cfg.open_wait_s, cfg.reply_wait_s), rec.account_id)

    async def _operator_start(self, rec: MessageRecord) -> None:
        """«Добрый день» of the operator (D-AS-21): the open appeal of the player goes on with Autosup; none - the
        player's messages since the last message of the account (at most `start_hours`, not in an appeal yet) make
        one. The flow then goes as usual; where it stops, `logs` says so."""
        rt = self.svc.runtime()
        if TS_api.config(rt) is None:
            return
        pool, tg_id, account_id = self.svc.db.pool, rec.chat_id, rec.account_id
        at = datetime.fromtimestamp(rec.msg_date, UTC)
        t = await TS_api.open_appeal(pool, tg_id, account_id)
        if t is None:
            last = await pool.fetchval(
                "SELECT max(msg_date) FROM messages WHERE chat_id = $1 AND account_id = $2 AND sender_id = $2 "
                "AND event = 'new' AND msg_date < $3", tg_id, account_id, at)
            rows = await pool.fetch(
                "SELECT DISTINCT ON (m.msg_id) m.msg_id, m.msg_date, m.text, m.media_type FROM messages m "
                "WHERE m.chat_id = $1 AND m.account_id = $2 AND m.sender_id = $1 AND m.event = 'new' "
                "AND m.msg_date < $3 AND m.msg_date > greatest(coalesce($4::timestamptz, '-infinity'), "
                "$3::timestamptz - make_interval(secs => $5::float8)) AND NOT EXISTS (SELECT 1 FROM "
                "ts_appeal_messages x JOIN ts_appeals a ON a.id = x.appeal_id WHERE x.account_id = m.account_id "
                "AND x.msg_id = m.msg_id AND a.account_id = m.account_id) "
                "ORDER BY m.msg_id, m.version DESC", tg_id, account_id, at, last, self.cfg().start_hours * 3600)
            if not rows:
                rows = await self._dialog_tail(tg_id, account_id, at)  # written before the account was in the pool
            if not rows:
                self.svc.notify(as_card(f"{PREFIX}: «Добрый день» в диалоге {await self.who(tg_id)} — сообщений игрока "
                                "без ответа нет: автосап ждёт его вопроса", logcard.NOTICE))
                return
            # Taken before D-TS-15 into the appeal of another account: they belong to the dialog with this one.
            await pool.execute(
                "DELETE FROM ts_appeal_messages x USING ts_appeals a WHERE a.id = x.appeal_id AND x.account_id = $1 "
                "AND x.msg_id = ANY($2::bigint[]) AND a.account_id <> $1", account_id, [int(r["msg_id"]) for r in rows])
            woke = False
            for r in sorted(rows, key=lambda x: (x["msg_date"], x["msg_id"])):
                woke |= await TS_api.receive(pool, rt, TS_api.PlayerMessage(
                    tg_id=tg_id, account_id=account_id, msg_id=int(r["msg_id"]), msg_date=r["msg_date"],
                    text=r["text"] or "", media_type=r["media_type"], force=True))
            if woke:
                self.svc.wake_protocols()
            t = await TS_api.open_appeal(pool, tg_id, account_id)
            if t is None:
                return
        await self.opening.operator_start(t)

    async def _dialog_tail(self, tg_id: int, account_id: int, at: datetime) -> list[dict[str, Any]]:
        """The messages Autocash never got (written before the account joined the pool, or while it was away): the
        dialog is read from Telegram (`start_hours` back, one read at the background priority) and stored the way
        of the history (source backfill); the player's ones after the last message of the account are returned."""
        read, deliver = self.svc.read_dialog, self.svc.deliver_history
        if read is None:
            return []
        try:
            events = await read(account_id, tg_id, at - timedelta(hours=self.cfg().start_hours), 100)
        except Exception:
            log.warning("AS: the dialog %s via %s is not read", tg_id, account_id, exc_info=True)
            return []
        events = [e for e in events if e.date is not None and e.date < at]
        if deliver is not None and events:
            await deliver(account_id, events)  # into `messages`: the flow reads the texts and the file names there
        own = [e.date for e in events if e.sender_id == account_id and e.date is not None]
        last = max(own) if own else None
        return [{"msg_id": e.msg_id, "msg_date": e.date, "text": e.text, "media_type": e.media_type}
                for e in events if e.sender_id == tg_id and e.kind == "new" and (last is None or (e.date or at) > last)]

    async def _new_question(self, rec: MessageRecord) -> None:
        """A message after the extra question that is not «нет / спасибо» is a new question: the appeal is done and
        the message opens a new one (D-AS-16)."""
        pool = self.svc.db.pool
        t = await TS_api.open_appeal(pool, int(rec.sender_id or 0), rec.account_id) \
            if TS_api.config(self.svc.runtime()) else None
        if t is None or t.stage != "F-more":
            return
        from autocash.modules.autosup.AS_flow import from_closing
        if rec.text and from_closing(rec.text, self.cfg().done_answers):
            return
        if await TS_api.close(pool, t.id, "new_question", "done"):
            await self.flow._log(t, f"new:{rec.msg_id}", "после доп. вопроса — новый вопрос: обращение решено "
                                                         "(done), открыто новое")

    async def _pending(self) -> None:
        """The messages of the players who are silent `reply_wait_s`: handled in their order (the opening, the
        flow, the ID)."""
        pool = self.svc.db.pool
        wait = self.cfg().reply_wait_s
        players = await pool.fetch(
            "SELECT tg_id FROM as_pending GROUP BY tg_id "
            "HAVING max(added_at) <= now() - make_interval(secs => $1::float8) LIMIT 50", wait)
        for p in players:
            rows = await pool.fetch("DELETE FROM as_pending WHERE tg_id = $1 RETURNING account_id, msg_id, msg_date, "
                                    "text, taken", p["tg_id"])
            for r in sorted(rows, key=lambda x: (x["msg_date"], x["msg_id"])):
                try:
                    await self._after_wait(int(p["tg_id"]), int(r["account_id"]), int(r["msg_id"]), r["msg_date"],
                                           r["text"], bool(r["taken"]))
                except Exception:
                    log.exception("AS: the message %s of %s is not handled", r["msg_id"], p["tg_id"])

    async def _after_wait(self, tg_id: int, account_id: int, msg_id: int, msg_date: datetime,
                          text: str | None, taken: bool) -> None:
        if taken:
            await self.opening.on_message(tg_id, account_id, msg_id, text or "")
        if not text or not self.on(account_id):
            return
        row = await self.svc.db.pool.fetchrow(
            "SELECT account_id, contact, state, contact_at, asked_at FROM as_dialogs "
            "WHERE tg_id = $1 AND state IN ('grace', 'awaiting_id') AND expires_at > now()", tg_id)
        if row is None:
            return
        since = row["asked_at"] if row["state"] == "awaiting_id" else row["contact_at"]
        if since is not None and msg_date < since - timedelta(seconds=1):
            return  # written before the first message / the request
        fid = find_id(text)
        if fid is None:
            return  # messages without an ID do not end the wait
        await self._register(tg_id, account_id, row["contact"], "reply", msg_id, fid)

    # ---- the ticket system (D-TS-1, D-TS-3) -------------------------------------------------------
    async def _to_ts(self, rec: MessageRecord) -> bool:
        """Hand a private message of a player to TS (staff and Telegram's service messages are not tickets).
        False: the message is not for TS."""
        rt = self.svc.runtime()
        tg_id = int(rec.sender_id or 0)
        if TS_api.config(rt) is None or rec.source == "backfill" or not self.person(tg_id, rec.sender_role):
            return False  # history is never a ticket (D-TS-4); TS also drops messages written before it started
        pool = self.svc.db.pool
        media = await pool.fetchval("SELECT media_type FROM messages WHERE trace_id = $1::uuid LIMIT 1",
                                    rec.trace_id) if rec.trace_id else None
        at = datetime.fromtimestamp(rec.msg_date, UTC)
        schedule = self.schedule(rec.account_id)
        # Out of the working hours (and Autosup on): a CA ticket - held till the morning question (D-AS-13).
        hold_since = schedule.closed_since(at) if self.on(rec.account_id) and not schedule.is_open(at) else None
        msg = TS_api.PlayerMessage(tg_id=tg_id, account_id=rec.account_id, msg_id=rec.msg_id, msg_date=at,
                                   text=rec.text, media_type=media, hold_since=hold_since)
        if await TS_api.receive(pool, rt, msg):
            self.svc.wake_protocols()
        return True

    async def who(self, tg_id: int) -> str:
        """The player for the records in `logs`: TGID (@username, MelID …, PlayerID #N)."""
        pool = self.svc.db.pool
        user = await pool.fetchrow("SELECT username FROM rm_users WHERE tg_id = $1", tg_id)
        mels = await players_store.mels_of_tg(pool, tg_id)
        player_id = await players_store.player_of(pool, "tg", tg_id)
        about = [f"@{user['username']}"] if user is not None and user["username"] else []
        more = f" и ещё {len(mels) - 5}" if len(mels) > 5 else ""  # a player may have thousands of MelIDs
        about += [f"MelID {', '.join(mels[:5])}{more}"] if mels else []
        about += [f"PlayerID #{player_id}"] if player_id is not None else []
        return f"{tg_id} ({', '.join(about)})" if about else str(tg_id)

    async def who_parts(self, tg_id: int) -> list[logcard.Part]:
        """The player in a card (D-LOG-1): @username (or the TGID), MelID, PlayerID - values to copy."""
        pool = self.svc.db.pool
        mels = await players_store.mels_of_tg(pool, tg_id)
        player_id = await players_store.player_of(pool, "tg", tg_id)
        parts: list[logcard.Part] = [logcard.User(tg_id)]
        if mels:
            parts += [" · MelID ", logcard.Code(", ".join(mels[:5]))]
            parts += [f" и ещё {len(mels) - 5}"] if len(mels) > 5 else []
        if player_id is not None:
            parts += [" · PlayerID ", logcard.Code(f"#{player_id}")]
        return parts

    async def _appeal_log(self, appeal_id: int, data: dict[str, Any]) -> None:
        """The case of an appeal is defined -> one record in `logs` (D-TS-3); once per appeal (the dedup key)."""
        rt = self.svc.runtime()
        logs = rt.config.service_chats.logs
        if logs is None:
            return
        tg_id, account_id = int(data["tg_id"]), int(data["account_id"])
        words = ", ".join(f"«{w}»" for w in data.get("trigger") or [])
        reason = data.get("reason")
        trigger = (f"{words} — депозит и вывод в одном сообщении" if reason == "mixed"
                   else f"код вывода {words} найден в выводах игрока" if reason == "code"
                   else words if words else "нет за первую минуту")
        category = data.get("category")
        ru = CATEGORY_RU.get(category or "", "не определена")
        c = logcard.card("TS", f"Обращение #{appeal_id} — {ru}")
        c.row("игрок", *await self.who_parts(tg_id))
        c.row("аккаунт", logcard.User(account_id))
        c.row("триггер", *logcard.auto(trigger))
        self.svc.notify(c, dedup_key=f"{NAME}:appeal:{appeal_id}:{category}")

    async def _command(self, event: Event, ctx: Context) -> None:
        rec = event.record
        rt = self.svc.runtime()
        if rec.origin == "system":
            return
        if not can_run(rt, rec.sender_id, rec.chat_id, "as"):
            deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, "as")  # the chat gets nothing (D-RM-8)
            ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
            return
        if rt.group_role(rec.chat_id) not in (SWITCH_ROLE, COMMAND_ROLE):
            ctx.reply(f"Команда /as работает только в группе с ролью {SWITCH_ROLE}.", rule="command.as",
                      kind="command_reply")
            return
        arg = str((event.fields.get("args") or ["?"])[0]).lower()
        account = rec.account_id
        state = "включён" if self.on(account) else "выключен"
        if arg in ("on", "off"):
            if rt.directory.user_role(rec.sender_id) not in SWITCH_ROLES:  # admin and above (customer 2026-12-03)
                deny(self.svc.notify, rt, rec.sender_id, rec.chat_id, "as")
                ctx.finish(Status.CANCELLED, Reason.ACCESS_DENIED)
                return
            wanted = arg == "on"
            if wanted != self.on(account):
                await self.svc.db.pool.execute(
                    "INSERT INTO as_account_settings (account_id, enabled, updated_by) VALUES ($1, $2, $3) "
                    "ON CONFLICT (account_id) DO UPDATE SET enabled = EXCLUDED.enabled, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()", account, wanted, rec.sender_id)
                self.switch[account] = wanted
                self.svc.notify(logcard.card("AS", f"Autosup {'включён' if wanted else 'выключен'}",
                                             logcard.SUCCESS)
                                .row("аккаунт", logcard.User(account))
                                .row("автор", logcard.User(rec.sender_id or 0)))
            ctx.reply(f"Autosup на этом аккаунте {'включён' if self.on(account) else 'выключен'}.",
                      rule="command.as", kind="command_reply")
            return
        waiting = await self.svc.db.pool.fetchval(
            "SELECT count(*) FROM as_dialogs WHERE state IN ('grace', 'awaiting_id')")
        done = await self.svc.db.pool.fetchval("SELECT count(*) FROM as_dialogs WHERE state = 'done'")
        hours = "\n".join(f"Аккаунт {a}: {s.describe()}" for a, s in sorted(self.schedules.items()))
        hours += f"\nОстальные аккаунты: {AS_accounts.DEFAULT.describe()}"
        ctx.reply(f"Autosup на этом аккаунте {state}. Ждут ID: {waiting}, получено ID: {done}.\n"
                  f"{hours}\n/as on — включить, /as off — выключить.", rule="command.as", kind="command_reply")

    # ---- the player ------------------------------------------------------------------------------
    async def _register(self, tg_id: int, account_id: int, contact: str, found_in: str, msg_id: int,
                        fid: FoundId) -> None:
        link = await players_store.add_link(self.svc.db.pool, tg_id, fid.mel_id, source=NAME,
                                       ref=f"{account_id}:{msg_id}")
        await self.svc.db.pool.execute(
            "INSERT INTO as_dialogs (tg_id, account_id, contact, state, mel_id, found_in, msg_id, player_id) "
            "VALUES ($1, $2, $3, 'done', $4, $5, $6, $7) ON CONFLICT (tg_id) DO UPDATE SET state = 'done', "
            "mel_id = EXCLUDED.mel_id, found_in = EXCLUDED.found_in, msg_id = EXCLUDED.msg_id, "
            "player_id = EXCLUDED.player_id, updated_at = now()",
            tg_id, account_id, contact, fid.mel_id, found_in, msg_id, link.player_id)
        log.info("AS: user %s -> player %s, MelID %s (%s, %s)", tg_id, link.player_id, fid.mel_id, contact, found_in)
        if link.joined:
            joined = ", ".join(f"#{p}" for p in link.joined)
            self.svc.notify(as_card(f"{PREFIX}: MelID {fid.mel_id} пользователя {tg_id} связал игроков: "
                            f"{joined} присоединён к #{link.player_id}", logcard.INFO))
        # Feedback (customer 2026-12-02, D-AS-17): the player's message is pinned only when it is the MelID alone (no
        # spaces) or the MelID and a withdrawal code; otherwise Autosup writes the MelID normalized and pins its own.
        text = await self.svc.db.pool.fetchval(
            "SELECT text FROM messages WHERE chat_id = $1 AND msg_id = $2 AND account_id = $3 "
            "ORDER BY version DESC LIMIT 1", tg_id, msg_id, account_id)
        if fid.spaced or not plain_id(text or "", fid.mel_id):
            # The greeting (when due) goes alone before: the pinned message is the MelID only.
            key = f"{NAME}:id:{tg_id}:{msg_id}"
            await self.to_player(tg_id, account_id, OutboundDraft(
                chat_id=tg_id, text="", rule="greeting", kind="client_reply", via_account=account_id,
                dedup_key=f"{key}:greeting"), only_greeting=True)
            await self.to_player(tg_id, account_id, OutboundDraft(
                chat_id=tg_id, text=fid.mel_id, rule="id_normalized", kind="client_reply", via_account=account_id,
                pin_after_send=True, dedup_key=key), greet=False)
        else:
            await self._outbox(OutboundDraft(
                chat_id=tg_id, text="", rule="pin_id", kind="client_reply", via_account=account_id, action="pin",
                pin_msg_id=msg_id, dedup_key=f"{NAME}:pin:{tg_id}:{msg_id}"))
        # The flow of the appeal goes on (D-AS-14).
        await self.opening.after_register(tg_id, account_id, fid.mel_id, msg_id)

    async def _outbox(self, draft: OutboundDraft) -> None:
        create = self.svc.outbox
        if create is None:
            raise RuntimeError("the Outbox is not available to the module")
        await create(draft, NAME)

    # ---- background: the end of the 60 s and of the 7 days -----------------------------------------
    async def periodic(self) -> None:
        pool = self.svc.db.pool
        await self._pending()  # the messages of the players silent for 15 s (D-AS-16)
        due = await pool.fetch("SELECT tg_id, account_id, contact_at FROM as_dialogs "
                               "WHERE state = 'grace' AND ask_at <= now() ORDER BY ask_at LIMIT 50")
        for row in due:
            tg_id, account_id = int(row["tg_id"]), int(row["account_id"])
            if not self.on(account_id):
                await pool.execute("UPDATE as_dialogs SET state = 'expired', updated_at = now() WHERE tg_id = $1",
                                   tg_id)
                continue
            # An ID written in the 60 s whose message was handled before the wait began (the first message).
            messages = await pool.fetch(
                "SELECT msg_id, text FROM messages WHERE chat_id = $1 AND sender_id = $1 AND account_id = $2 "
                "AND event = 'new' AND msg_date >= $3::timestamptz - interval '1 second' AND text IS NOT NULL "
                "ORDER BY msg_date, msg_id", tg_id, account_id, row["contact_at"])
            found = self._one_id([(int(m["msg_id"]), str(m["text"])) for m in messages], tg_id)
            state = await pool.fetchval("SELECT state FROM as_dialogs WHERE tg_id = $1", tg_id)
            if state != "grace":
                continue  # taken meanwhile by a message
            if found is not None:
                msg_id, fid = found
                contact = await pool.fetchval("SELECT contact FROM as_dialogs WHERE tg_id = $1", tg_id)
                await self._register(tg_id, account_id, str(contact), "reply", msg_id, fid)
            elif not self.schedule(account_id).is_open(datetime.now(UTC)):
                # Out of hours the request is not sent; an ID written later is still taken (D-AS-8).
                await pool.execute(
                    "UPDATE as_dialogs SET state = 'awaiting_id', asked_at = contact_at, ask_skipped_at = now(), "
                    "updated_at = now() WHERE tg_id = $1 AND state = 'grace'", tg_id)
            else:
                await self._ask(tg_id, account_id)
        expired = await pool.execute(
            "UPDATE as_dialogs SET state = 'expired', updated_at = now() "
            "WHERE state IN ('grace', 'awaiting_id') AND expires_at <= now()")
        if expired and expired != "UPDATE 0":
            log.info("AS: waiting for the ID stopped: %s", expired)
        await self.opening.periodic()  # the end of the first seconds of the tickets (D-AS-10)
        await self.flow.periodic()  # 24 h of silence close an appeal


_WORDS = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
_CODE = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9]{4}$")


def plain_id(text: str, mel_id: str) -> bool:
    """The message is the MelID alone, or the MelID and a withdrawal code (4 latin letters and digits)."""
    words = _WORDS.findall(text)
    if words == [mel_id]:
        return True
    return len(words) == 2 and mel_id in words and bool(_CODE.match(next(w for w in words if w != mel_id)))
