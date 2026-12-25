"""Configuration of the bot (config/autocash.yaml → modules.bot.config) and its credentials (.env, D-BOT-1).

The token comes from the .env copied from the old Cash Support Bot (aiogram), which has no API ID / HASH:
BOT_login takes them from the .env (BOT_API_ID / BOT_API_HASH) or from account.env of an account of the pool.
Roles - Role Manager (D-BOT-3).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel

from autocash.accounts import ACCOUNTS_DIR, load_accounts
from autocash.bot import BOT_phrases as phrases

ROOT = Path(__file__).resolve().parents[2]


class BotTexts(BaseModel):
    no_rights: str = "Команда недоступна."
    start_stub: str = "Вы - {role}"  # /start of a role without its own flow
    role_stub: str = "Раздел для роли {role} в разработке."
    role_usage: str = ("Роль: {role} (Role Manager), вид: {view}.\n"
                       "/bot role <роль> — смотреть бота как роль; роли выдаёт /urole\n"
                       "Роли: {roles}")
    role_unknown: str = "Нет такой роли: {role}. Роли: {roles}"
    role_view_set: str = "Бот показан как для роли {role}. Вернуться: /bot role {own}"
    role_view_reset: str = "Бот показан как для вашей роли {role}."
    bot_usage: str = "/bot role — роли в боте"
    # the flow of casher (D-BOT-7): casher and casher_polygon of Role Manager
    casher_start: str = "Вы — кассир."
    casher_polygon_start: str = "Вы — кассир Полигона."
    # the flow of user (D-BOT-2)
    menu: str = "Выберите, с чем помочь:"
    appeal_open: str = "Опишите ваш вопрос"
    appeal_exists: str = "У вас уже есть открытое обращение. Опишите ваш вопрос или закройте обращение."
    appeal_closed: str = "Обращение закрыто."
    close_button: str = "Закрыть обращение"
    # D-BOT-9: the first message of a user takes away the reply keyboard of the old bot (Тикеты, Пушер, …), once.
    keyboard_cleared: str = "Меню обновлено."
    # botsup (D-BOT-5)
    back_button: str = "« Назад"
    # the appeal went to the operator; a list - variants, one the player has not seen yet (D-AS-43)
    handover: str | list[str] = "Передал ваш вопрос оператору"
    off_hours: str | list[str] = "Ответ поступит в начале рабочего дня, после 11:00 по МСК"  # out of `operator_hours`
    unavailable: str = "Сейчас не могу ответить автоматически. Нажмите «Позвать оператора»."  # AS 1.0 not loaded


class BotButton(BaseModel):
    """A button of the menu of user (D-BOT-2, D-BOT-5). action: none - does nothing yet; appeal - an appeal to the
    operator at once; menu - the next menu (`items`); flow - botsup: an appeal led by AS 1.0 from the stage `stage`;
    url - a link button (`url`), Telegram opens it, the bot gets no press."""
    code: str
    title: str
    action: str = "none"  # none | appeal | menu | flow | url
    url: str = ""  # url: the link (t.me/<bot>?start=<payload> - Telegram sends «/start <payload>» to that bot)
    category: str = "OTHER"  # appeal / flow: the category of AS 1.0 (as1_categories)
    case_type: str = "N/A"  # appeal / flow: the case type of AS 1.0 (as1_case_types)
    stage: str = ""  # flow: the stage of AS 1.0 the appeal starts in
    text: str = ""  # menu: the text above its buttons ("" - the title)
    items: list[BotButton] = []  # menu: its buttons
    when: dict[str, bool] = {}  # rules of visibility: {"scamer": true} - only a scamer sees it


class BsButton(BaseModel):
    """A button under a question of AS 1.0 (botsup): its text and the result of the stage it gives."""
    text: str
    result: str


def _b(text: str, result: str) -> BsButton:
    return BsButton(text=text, result=result)


YES_NO = [[_b("Да", "yes"), _b("Нет", "reply")]]
DEFAULT_BS_BUTTONS: dict[str, list[list[BsButton]]] = {
    "BS-MEL-CONFIRM": YES_NO,  # «Ваш ID — …?»
    "BS-DOP-CONFIRM": YES_NO,  # «Обращаетесь по заявке …?»
    "BS-WW-CONFIRM": YES_NO,  # «Обращаетесь по выводу …?»
    "MORE": [[_b("Да", "yes"), _b("Нет, спасибо", "done")]],
    "RETURN-ASK": [[_b("Да", "yes"), _b("Нет", "reply")]],
    "ASK-DOPWW": [[_b("Депозит", "DOP"), _b("Вывод", "WW")]],
    "ASK-TOPIC": [[_b("Депозит", "DOP"), _b("Вывод", "WW")], [_b("Как пополнить", "HOW2DOP"),
                                                               _b("Как вывести", "HOW2WW")],
                  [_b("Промо", "PROMO"), _b("Блокировка", "BLOCK")], [_b("Другое", "none")]],
    "DOP<30-FACT": [[_b("Понятно, спасибо", "done")]],
    "WW<48-FACT": [[_b("Понятно, спасибо", "done")]],
}


class BotsupConfig(BaseModel):
    """Botsup (D-BOT-5): the appeals of «Вопрос по депозиту / выводу» led by the engine of AS 1.0 in the bot."""
    buttons: dict[str, list[list[BsButton]]] = DEFAULT_BS_BUTTONS  # stage -> rows of buttons instead of a typed reply
    bare: list[str] = ["BYE", "HELP", "HANDOVER"]  # stages whose messages have no «Назад / Позвать оператора»
    operator_hours: str = "11:00-23:00"  # MSK: out of them the player gets `texts.off_hours` at the handover
    log_role: str = "botlog"  # the groups of the cards of the appeals the bot closed itself (none yet - nothing)


DEFAULT_MENU = [
    BotButton(code="topup", title="Бот пополнения"),
    BotButton(code="promo", title="Промо и акции", action="appeal", category="PROMO", case_type="PROMO-GEN"),
    BotButton(code="deposit", title="Вопрос по депозиту", action="menu", items=[
        BotButton(code="how2dop", title="Как пополнить", action="flow", stage="HOW2DOP-INSTR", category="DOP",
                  case_type="HOW2DOP"),
        BotButton(code="dop", title="Депозит не поступил", action="flow", stage="BS-MEL", category="DOP",
                  case_type="DOP-GEN")]),
    BotButton(code="withdrawal", title="Вопрос по выводу", action="menu", items=[
        BotButton(code="how2ww", title="Как вывести", action="flow", stage="HOW2WW-INSTR", category="WW",
                  case_type="HOW2WW"),
        BotButton(code="ww", title="Вывод не поступил", action="flow", stage="BS-MEL", category="WW",
                  case_type="WW-GEN")]),
    BotButton(code="general", title="Общие вопросы", action="flow", stage="ASK-TOPIC", category="N/A"),
    BotButton(code="partner", title="Стать партнёром"),
    BotButton(code="operator", title="Позвать оператора", action="appeal", category="OTHER"),
    BotButton(code="blocked", title="Почему меня заблокировали?", action="appeal", category="BLOCK",
              case_type="BLOCK-GEN", when={"scamer": True}),
]


class TaskKind(BaseModel):
    """A kind of task of a cashier (D-BOT-8): the button in the bot and the first line of the card."""
    code: str
    button: str  # the button of the menu of the cashier
    title: str  # the type of the request: the first line of the card, the board
    slot: bool = False  # the date (next `days` days) and the hour are chosen first; the card has them as its text
    ask_text: bool = True  # the cashier writes the text of the task
    geo: str = ""  # only for the kassas of this geo (orders_geo), D-BOT-13; empty - for all
    board: str = "Вопрос"  # the name on the board and in «Мои заявки» (customer 2026-12-16: all other - «Вопрос»)


class TasksConfig(BaseModel):
    """The tasks of the cashiers to the task groups of the managers (D-BOT-8)."""
    kinds: list[TaskKind] = [
        TaskKind(code="polygon", button="Записаться на полигон", title="Запись на полигон", slot=True,
                 ask_text=False, board="Полигон", geo="Россия"),
        TaskKind(code="contest", button="Создать конкурс", title="Создать конкурс", board="Конкурс"),
        TaskKind(code="other", button="Другая задача", title="Другая задача"),
    ]
    group_role: str = "mgr"  # the role of the task groups (/grole manager [Имя], D-RM-31)
    days: int = 5  # Запись на полигон: the next days offered, from tomorrow
    hours_from: int = 11  # ... and the hours (MSK), both ends included
    hours_to: int = 18
    zone: str = "Europe/Moscow"
    # The board (as the board of sup, D-CK-11): from `work_from` every `board_every_h` hours before `work_to`, pinned.
    work_from: str = "07:00"
    work_to: str = "24:00"
    board_every_h: float = 17.0  # one board a day, at work_from (as the board of failcheck, D-CK-9): then it is edited
    edit_every_s: float = 10.0
    board_title: str = "Задачи"

    def kind(self, code: str) -> TaskKind | None:
        return next((k for k in self.kinds if k.code == code), None)


class TaskTexts(BaseModel):
    menu: str = "Выберите задачу:"
    date: str = "Выберите дату:"
    time: str = "Выберите время на {date}:"
    ask_text: str = "Напишите текст задачи «{kind}» одним сообщением."
    sent: str = "Задача «{kind}» отправлена менеджеру."
    no_group: str = "Сейчас задачу некому принять. Попробуйте позже."
    cancel: str = "Отмена"
    cancelled: str = "Задача отменена."
    back: str = "« Назад"
    take: str = "Взять в работу"
    refuse: str = "Отказать"
    done: str = "Выполнено"
    decline: str = "Отклонено"
    # the last line of the card after a press; {who} - @username of the manager
    status_taken: str = "🔄 В работе — {who}"
    status_refused: str = "❌ Отказано — {who}"
    status_done: str = "✅ Выполнено — {who}"
    status_declined: str = "❌ Отклонено — {who}"
    # to the cashier in the bot after a press; {id}, {kind}, {who} - @username of the manager
    # the number of the task is not shown to the cashier (customer 2026-12-16); «взята в работу» and «выполнена» -
    # one of many phrases by chance (BOT_phrases.py)
    notify_taken: list[str] = phrases.TAKEN
    notify_refused: str = "⛔ По задаче «{kind}» отказано."
    notify_done: list[str] = phrases.DONE
    notify_declined: str = "⛔ Задача «{kind}» отклонена."
    # the card of the task for the manager: the type (bold), then the lines; no line without its value
    card_title: str = "📌 #{id} {kind}"
    card_kassa: str = "🏪 Касса: {v}"
    card_cashier: str = "👤 Кассир: {v}"
    card_contact: str = "📞 Контакт кассы: {v}"
    card_when: str = "🗓 Когда: {v}"
    card_text: str = "💬 {v}"
    card_created: str = "🕐 Создана: {v}"
    mine_button: str = "📋 Мои заявки"
    mine_title: str = "📋 Мои заявки ({n})"
    mine_none: str = "Открытых заявок нет."
    mine_yours: str = " · у вас"
    mine_taken: str = " · в работе"
    no_cassa: str = "—"  # the kassa of a cashier the base does not know (cashiers of Polygon)
    weekdays: list[str] = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


class ContentTexts(BaseModel):
    """«⭐ Content» of the role manager (D-BOT-10): the mailings of CB Content made in the bot."""
    manager_menu: str = "Меню менеджера"
    button: str = "⭐ Content"
    menu: str = "⭐ Content"
    create: str = "Создать рассылку"
    list_button: str = "Лист рассылок"
    add_source: str = "➕ Добавить источник"
    ask_source: str = "Введите текст, картинку, ссылку, TGID группы/канала/бота или кастомные эмодзи"
    added_emoji: str = "Эмодзи приняты, скачиваю их наборы целиком. Когда закончу, сайт сообщит «Эмодзи добавлены»"
    emoji_exists: str = "Наборы этих эмодзи уже добавлены или скачиваются"
    usual_emoji: str = "В сообщении нет кастомных эмодзи: обычные есть на сайте и так"
    added_text: str = "Текст добавлен"
    added_pic: str = "Пикча добавлена"
    added_link: str = "Ссылка добавлена"
    link_exists: str = "Такая ссылка уже есть в списке"
    added_bot: str = "Бот добавлен"
    added_channel: str = "Канал добавлен"
    added_group: str = "Группа добавлена"
    source_check: str = "⚠️ Источник на проверке ⚠️"
    source_exists: str = "Такой источник уже есть: {title}"
    pending_pick: str = "⚠️ Источник на проверке ⚠️ — выбрать его можно, когда он будет найден"
    no_source: str = "Не получилось добавить: {error}"
    back: str = "« Назад"
    abort: str = "Отмена"
    ask_target: str = "Выберете адрес"
    ask_pic: str = "Выберете пикчу"
    no_pic: str = "Без картинки"
    pic_item: str = "🖼 №{n}"  # a picture of CBC (cbc.pics)
    text_item: str = "📝 №{n} {line}"  # a text of CBC (cbc.texts)
    link_item: str = "🔗 {link}"  # a link of the mailings of CBC (cbc.runs)
    chosen_pic: str = "🖼 Картинка №{n}"
    chosen_text: str = "📝 Текст №{n}"
    design_item: str = "⚽ {title}"  # «Актуал матч» (D-CBC-22): the picture of the day, group cbc_design
    design_line: str = "Пикча: {title} — на день отправки"
    design_shown: str = "В предпросмотре — {file} (на {date})"
    design_none: str = ("⚠️ Пикчи на {date} ещё нет: опубликуйте {file} файлом в группе дизайна, иначе рассылка "
                        "не уйдёт")
    pic_again: str = "Пришлите картинку (любой файл) или нажмите «Без картинки»"
    ask_text: str = "Введите текст"
    ask_link: str = ("Пришлите ссылку\n\nСсылка на часть текста: «👀 link.com» — ею станет текст между двумя 👀 "
                     "(эмодзи любой). Можно несколько ссылок, каждая с новой строки")
    no_link: str = "Без ссылки"
    bad_link: str = ("Это не ссылка. Пришлите ссылку (https://…, t.me/…, @имя), ссылки с эмодзи («👀 link.com», каждая "
                     "с новой строки) или «-» — без ссылки")
    elink_line: str = "🔗 {e} «{part}» → {url}"  # a link by emoji (D-BOT-17)
    elink_bad: str = "⚠️ {e} — ссылка не создана: {why}"
    elink_why: dict[str, str] = {"unclosed": "нет закрывающего эмодзи", "inside": "внутри есть другой эмодзи",
                                 "empty": "между эмодзи нет текста", "missing": "в тексте нет такого эмодзи"}
    link_no_place: str = "⚠️ Ссылке {link} нет места в тексте: в бота кнопка «Участвовать» не ставится"
    ask_freq: str = "Как часто рассылка?"
    freq: dict[str, str] = {"once": "Однократно", "me": "Утром и вечером", "mid": "В середине дня",
                            "three": "Три раза в день", "week": "Раз в неделю"}
    ask_time: str = "Выберете время (кнопками, можно несколько, или текстом: 12, 15:30, 19:00)"
    bad_time: str = "Время — кнопкой или текстом: hh или hh:mm"
    ask_day: str = "Выберете день"
    days: list[str] = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    # Content 3.0 (D-BOT-12)
    ask_date: str = "Выберете дату (кнопкой или текстом: дд.мм, дд.мм.гг, дд.мм.гггг; несколько — через запятую)"
    bad_date: str = "Не понял дату. Пример: 20.12, 8.01.27 — дата не раньше сегодняшней"
    today: str = "Сегодня"
    tomorrow: str = "Завтра"
    done: str = "Готово"
    pick_some: str = "Выберите хотя бы одно"
    no_admins: str = ("Ни у одного аккаунта из пула нет прав администратора в канале {channel}, "
                      "перед публикацией выдайте права")
    fwd_wait: str = "Текст ещё пересылается в cbc database — нажмите «Утверждаем» ещё раз через пару секунд"
    fwd_failed: str = "Текст не переслан в cbc database: {error}. Создайте рассылку заново"
    no_reader: str = "В группе нет пользовательского аккаунта пула: текст некому переслать в cbc database"
    button_line: str = "Кнопка «Участвовать» → {link}"
    address_line: str = "Адрес: {target}"
    summary: str = "Адрес: {target}\nКогда: {when}"
    moved: str = "⏰ {time} сегодня уже прошло — рассылка будет завтра, {date}"
    approve: str = "Утверждаем"
    cancel: str = "Отмена"
    approved: str = "Будет выполнено, вы восхитительны! ✅"
    cancelled: str = "Отправлено в утиль, вы восхитительны! ♻️"
    expired: str = "Черновик рассылки устарел. Создайте её заново."
    failed: str = "Не создано: {error}"
    passed_group: str = "⏰ Content №{n}: {time} сегодня уже прошло — рассылка будет завтра, {date}"
    board_title: str = "⭐ Рассылки Content"
    board_empty: str = "нет"
    board_hint: str = "Отменить: «N отмена», N — номер рассылки"
    cancel_ok: str = "Рассылка №{n} отменена ♻️"
    cancel_missing: str = "Рассылки Content №{n} нет"
    cancel_closed: str = "Рассылка №{n} уже завершена"
    # Content 4.0 (D-BOT-16)
    kind_mail: str = "Рассылка"
    kind_once: str = "Один раз"
    add_mail: str = "Добавить рассылку"
    ask_name: str = "Введите название"
    name_taken: str = "Рассылка с таким названием уже есть, введите другое"
    ask_every: str = "Выберете регулярность (/cbc_time_help)"
    every: dict[str, str] = {"day": "Каждый день", "week": "Каждую неделю", "weekend": "Все выходные",
                             "month": "Раз в месяц"}
    ask_times: str = "Выберете время рассылки"
    ask_times_first: str = "Выберете время первой отправки"
    day_times: dict[str, str] = {"1": "Однократно", "2": "Два раза в день", "3": "Три раза в день",
                                 "4": "Четыре раза в день"}
    own_time: str = "Свое время"
    ask_own_time: str = "Введите время через запятую: 15, 16, 1 или 15:35, 17:38, 24:00"
    name_line: str = "Рассылка «{name}»"
    nearest_line: str = "Ближайшие отправки: {dates}"
    recounted: str = "Пока вы думали, первая отправка прошла — расписание пересчитано, проверьте ещё раз"
    new_text_name: str = "{name}: текст"
    new_pic_name: str = "{name} пикча"
    named_pic_item: str = "🖼 №{n} {name}"
    # «Лист рассылок» with buttons (D-BOT-17)
    keep: str = "✅ Без изменений"
    edit_hint: str = "Изменить картинку, текст или ссылки — нажмите на рассылку"
    edit_head: str = "Правка рассылки №{n}"
    edit_over: str = "Рассылка №{n} уже завершена, изменить её нельзя"
    edit_no_target: str = "Адреса рассылки №{n} больше нет, изменить её нельзя"
    edit_cancelled: str = "Правка отменена, рассылка №{n} осталась как была"
    edited: str = "✅ Изменена рассылка №{n}"
    board4_title: str = "⭐ Рассылки"
    board4_hint: str = "/cbc_start, /cbc_stop, /cbc_del — имя или номер рассылки\n/cbc send номер — отправить сейчас"


class ContentConfig(BaseModel):
    timezone: str = "Europe/Moscow"
    # the frequencies with fixed times (customer 2026-12-15): every day
    presets: dict[str, list[str]] = {"me": ["10:00", "19:00"], "mid": ["15:30"], "three": ["10:00", "15:30", "19:00"]}
    # Content 4.0: «Однократно … Четыре раза в день»
    day_presets: dict[str, list[str]] = {"1": ["15:30"], "2": ["10:00", "19:00"], "3": ["10:00", "15:30", "19:00"],
                                         "4": ["10:00", "13:00", "16:00", "19:00"]}
    pick: int = 10  # the pictures, texts, links of CBC offered as buttons at their steps (the newest)
    list_page: int = 20  # the mailings on a page of «Лист рассылок»
    group_role: str = "cbc"  # the work group of CB Content: the list is duplicated there, «время прошло» goes there
    texts: ContentTexts = ContentTexts()


class BotConfig(BaseModel):
    env_file: str = "autocash/bot/.env"  # relative to the project root
    api_account: str = ""  # a folder of accounts/ to take TG_API_ID / TG_API_HASH from; "" - the first account
    bot_account: int | None = None  # the bot of the pool this module answers for; None - any bot account
    card_role: str = "botincome"  # the role of the groups that get the cards of appeals
    # Accounts of the pool whose messages sent by Autocash itself (origin system: the test drive, AS_cli say) the bot
    # answers; a message typed by hand on an account of the pool (origin human) is answered always.
    testers: list[int] = []
    menu: list[BotButton] = DEFAULT_MENU
    operator_code: str = "operator"  # the button of the menu that calls the operator (also under every step)
    botsup: BotsupConfig = BotsupConfig()
    tasks: TasksConfig = TasksConfig()  # the flow of casher (D-BOT-8)
    task_texts: TaskTexts = TaskTexts()
    content: ContentConfig = ContentConfig()  # «⭐ Content» of the role manager (D-BOT-10)
    texts: BotTexts = BotTexts()

    def button(self, code: str) -> tuple[BotButton | None, BotButton | None]:
        """The button of the menu tree with this code and its menu (None - the main menu)."""
        def walk(items: list[BotButton], parent: BotButton | None) -> tuple[BotButton | None, BotButton | None]:
            for b in items:
                if b.code == code:
                    return b, parent
                found = walk(b.items, b)
                if found[0] is not None:
                    return found
            return None, None
        return walk(self.menu, None)


class CredentialsError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Credentials:
    token: str
    api_id: int
    api_hash: str


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def load_credentials(cfg: BotConfig, accounts_dir: Path = ACCOUNTS_DIR) -> Credentials:
    env_path = _path(cfg.env_file)
    if not env_path.exists():
        raise CredentialsError(f"нет файла {cfg.env_file}")
    env = dotenv_values(env_path)
    token = (env.get("BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or env.get("TOKEN") or "").strip()
    if not token:
        raise CredentialsError(f"в {cfg.env_file} нет BOT_TOKEN")
    api_id_raw = (env.get("BOT_API_ID") or "").strip()
    api_hash = (env.get("BOT_API_HASH") or "").strip()
    if api_id_raw.isdigit() and api_hash:
        return Credentials(token, int(api_id_raw), api_hash)
    accounts = [a for a in load_accounts(accounts_dir) if not cfg.api_account or a.name == cfg.api_account]
    if not accounts:
        raise CredentialsError("нет BOT_API_ID / BOT_API_HASH и аккаунта пула с TG_API_ID / TG_API_HASH")
    return Credentials(token, accounts[0].api_id, accounts[0].api_hash)
