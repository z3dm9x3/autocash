"""IF: the texts of the dialog in the bot and of the report of a mailing (D-IF-1)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

CATEGORIES: dict[str, str] = {"dop": "DOP", "ww": "WW", "sup": "SUP", "player": "Player"}
GROUP_ROLES: dict[str, str] = {"dop": "dop", "ww": "ww", "sup": "sup"}  # the category → the role of the groups
INFO_ROLE = "info"

BUTTON = "ℹ️ Informator ℹ️"
ASK_TEXT = "Введите текст"
TEXT_AGAIN = "Нужен текст сообщения (можно с картинкой). Введите текст"
ASK_CATEGORY = "Выберете категорию получателя"
ASK_PLAYERS = "Введите список игроков"
PLAYERS_AGAIN = "Не нашёл ни одного ID. Введите список игроков (MelID или TGID) или нажмите кнопку"
ACTIVE_ON = "🟢 Активные"
ACTIVE_OFF = "⚪️ Все"
EVERYONE = "Всем"
VIP = "VIP"
SEND = "Отправить"
CANCEL = "Отмена"
BACK = "« Назад"
CANCELLED = "Отменено ♻️"
EXPIRED = "Черновик устарел. Начните заново: ℹ️ Informator ℹ️"
NO_GROUPS = "Таких групп нет"
GROUPS_HEAD = "{cat}: выберите группы ({mode}). Выбрано: {chosen} из {total}"
MODE_ACTIVE = "только активные"
MODE_ALL = "все"
NOTHING_CHOSEN = "Выберите хотя бы одну группу"
PLAYERS_HEAD = "Игроки: {who}\nПолучателей: {n}"
GROUPS_CONFIRM = "Получатели: {cat} ({mode}), групп: {n}\n{names}"
PLAYERS_MISSING ="Не найден TGID: {ids}"
WHO = {"all": "все (команда /mailing)", "vip": "VIP", "ids": "по списку"}
NO_INFO = "Нет группы с ролью info (/grole <ID> info), в ней должен быть аккаунт пула"
NO_PLAYERS = "Нет получателей"
PIC_WAIT = "Картинка ещё сохраняется в cbc db. Нажмите «Отправить» через несколько секунд"
QUEUED = "Рассылка №{n} поставлена в очередь"
ERROR = "Не поставлено: {error}"


def players_ids(items: list[str], limit: int = 40) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" … (+{len(items) - limit})" if len(items) > limit else "")


def report(mailing_id: int, at: datetime, sent: int, failed: list[str], text: str, tz: str = "Europe/Moscow") -> str:
    """The report of a mailing: number, date and time, sent, not sent (a list of IDs / groups), the text."""
    when = at.astimezone(ZoneInfo(tz))
    lines = [f"Рассылка №{mailing_id}", f"Дата время: {when:%d.%m.%Y %H:%M}", f"Отправлено: {sent}"]
    if failed:
        lines.append(f"Не отправлено: {players_ids(failed, 60)}")
    shown = text if len(text) <= 800 else text[:800] + "…"
    lines.append(f"Текст: {shown}")
    return "\n".join(lines)
