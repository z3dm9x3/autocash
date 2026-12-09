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
    # botsup (D-BOT-5)
    back_button: str = "« Назад"
    # the appeal went to the operator; a list - variants, one the player has not seen yet (D-AS-43)
    handover: str | list[str] = "Передал ваш вопрос оператору"
    off_hours: str | list[str] = "Ответ поступит в начале рабочего дня, после 11:00 по МСК"  # out of `operator_hours`
    unavailable: str = "Сейчас не могу ответить автоматически. Нажмите «Позвать оператора»."  # AS 1.0 not loaded


class BotButton(BaseModel):
    """A button of the menu of user (D-BOT-2, D-BOT-5). action: none - does nothing yet; appeal - an appeal to the
    operator at once; menu - the next menu (`items`); flow - botsup: an appeal led by AS 1.0 from the stage `stage`."""
    code: str
    title: str
    action: str = "none"  # none | appeal | menu | flow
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
