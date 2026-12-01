"""CBC: the short instructions of `/cbc info` (D-CBC-15, CBC_guide.md).

`/cbc info` sends a menu: a command and what it explains. `/cbc info <topic>` sends one instruction, step by
step, in plain words. The commands in the texts are written between backticks: they become monospace in
Telegram, a tap copies the whole command. No FAQ and no errors here: those are in CBC_guide.md.
"""

# ruff: noqa: E501  (the instructions are prose: a line is a sentence)
from __future__ import annotations

from autocash.modules.combinator.CBC.CBC_text import CODE, Entities, units

BOLD = "MessageEntityBold"
MENU_HEAD = "CBC — инструкции. Нажмите на команду, она скопируется, останется отправить:"

# topic -> (what it explains, the instruction). The topic is what comes after `/cbc info`: short and simple.
TOPICS: dict[str, tuple[str, str]] = {
    "text": ("Как добавить текст рассылки", """1. Отправьте: `/cbc addtext`
2. Следом пришлите сам текст рассылки.
3. Хотите, чтобы часть слов стала ссылкой? Возьмите их в значки &: &Жми сюда&. Значки пропадут, а слова станут ссылкой на пост. Не поставили ни одной ссылки — ссылкой станет слово УЧАСТВОВАТЬ.
4. Бот ответит «шаблон №… сохранён». Запомните этот номер: по нему вы выбираете текст.

Все тексты: `/cbc text list`"""),
    "pic": ("Как добавить картинку", """1. Отправьте: `/cbc addpic`
2. Следом пришлите картинку. Обычным фото, не файлом.
3. Бот ответит «изображение №… сохранено». Запомните этот номер.

Все картинки: `/cbc pic list`"""),
    "time": ("Как один раз отправить рассылку", """1. Отправьте: `/cbc 25.12 15:00 1 2`
   25.12 — число и месяц, 15:00 — время по Москве, 1 — номер текста, 2 — номер картинки.
2. Перешлите в этот чат нужный пост из канала.
3. Бот пришлёт копию рассылки и спросит «Отправляем?». Ответьте на вопрос: да. («Нет» — отмена.)
4. Бот ответит «запланировано». В назначенное время всё отправится само.

Без картинки: не пишите последнюю цифру, а на вопрос бота ответьте «да»."""),
    "every": ("Как отправлять рассылку по дням недели, числам или каждый день", """Пишете так же, как для одного раза, только вместо даты — слово:
`/cbc mon 15:00 1 2` — каждый понедельник
`/cbc 28.хх 15:00 1 2` — каждое 28 число месяца
`/cbc everyday 15:00 1 2` — каждый день

1. Отправьте нужную команду.
2. Перешлите пост из канала.
3. Бот пришлёт копию рассылки и спросит «Отправляем?». Ответьте: да.
4. Готово: рассылка идёт сама, каждый раз с этим постом, пока вы её не остановите. Спрашивать каждый раз не будет.

Дни недели: mon, tue, wed, thu, fri, sat, sun.
Как остановить: `/cbc info list`"""),
    "st": ("Как задать время один раз для всех рассылок", """1. Задайте набор времени: `/cbc addtime 1 10:00, 15:00`
   Можно одно время, можно несколько через запятую.
2. Вместо часов пишите st1: `/cbc mon st1 1 2`
3. Если в наборе несколько времён, рассылка уйдёт в каждое из них.

Все наборы: `/cbc time list`"""),
    "w": ("Как отправлять рассылку, когда в канале выходит пост", """Бот следит за каналом. Вышел пост с нужным словом — он сам отправит рассылку со ссылкой на этот пост.

1. Заранее добавьте текст и картинку: `/cbc info text`, `/cbc info pic`
2. Отправьте: `/cbc w @mbkassarucash 1 2 15:00 trg="макароны"`
   @mbkassarucash — канал, 1 — номер текста, 2 — номер картинки, 15:00 — время отправки, макароны — слово, которое бот ищет в новых постах.
3. Бот покажет пример рассылки и спросит. Ответьте: да.
4. Готово. Пост без этого слова бот пропускает. Спрашивать про каждый пост не будет.

Вместо времени можно: now — сразу, 30m — через 30 минут, 2h — через 2 часа, mon 15:00 — в понедельник в 15:00.
Как остановить: `/cbc info list`"""),
    "list": ("Как посмотреть и убрать рассылки, тексты и картинки", """1. Отправьте: `/cbc list`. Бот покажет все рассылки по порядку.
2. Рядом с каждой — серая команда, например `/cbc del 5`. Нажмите на неё, она скопируется. Отправьте её: рассылка снята.

То же самое с текстами и картинками:
`/cbc text list` — все тексты, убрать: `/cbc deltext 1`
`/cbc pic list` — все картинки, убрать: `/cbc delpic 1`"""),
}


def mark(source: str) -> tuple[str, Entities]:
    """A text with `commands` between backticks: the backticks go, each command becomes monospace."""
    out, ents = "", []
    for i, part in enumerate(source.split("`")):
        if i % 2:
            ents.append({"_": CODE, "offset": units(out), "length": units(part)})
        out += part
    return out, ents


def menu() -> tuple[str, Entities]:
    rows = "\n".join(f"`/cbc info {key}` — {title}" for key, (title, _) in TOPICS.items())
    return mark(f"{MENU_HEAD}\n\n{rows}\n\nВсе команды списком: `/cbc help`")


def topic(key: str) -> tuple[str, Entities] | None:
    """One instruction: its title in bold, then the steps; None if there is no such topic."""
    found = TOPICS.get(key)
    if found is None:
        return None
    title, body = found
    plain, ents = mark(body)
    head = f"{title}\n\n"
    shift = units(head)
    return head + plain, [{"_": BOLD, "offset": 0, "length": units(title)},
                          *({**e, "offset": int(e["offset"]) + shift} for e in ents)]


def answer(key: str | None) -> tuple[str, Entities]:
    """The answer to `/cbc info [topic]`: the menu, or the instruction, or the menu's way for an unknown word."""
    if key is None:
        return menu()
    found = topic(key)
    if found is not None:
        return found
    return f"CBC: нет такой инструкции «{key}». Список: /cbc info", []
