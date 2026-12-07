"""The cards of `logs` (D-LOG-1): the module in brackets first, one emoji of the kind, fields with ├ / └, values to
copy as code, people by @username, messages as links; a plain «PREFIX: …» text becomes a card of its module."""

from __future__ import annotations

from autocash.core import logcard
from autocash.core.alerts import as_card
from autocash.core.logcard import Code, Msg, User, auto, card


def test_a_card_renders_the_module_the_emoji_the_fields_and_the_entities() -> None:
    c = (card("AS", "Обращение #1022 · депозит", logcard.SUCCESS)
         .row("", *auto("найден депозит 1537352 — переслан игроку"))
         .row("игрок", User(7319256196), " · MelID ", Code(832846959))
         .row("карточка", Msg("открыть", -1003920797117, 55))
         .row("пусто", ""))
    text, entities = c.with_names({7319256196: "nik"}).render()
    assert text == ("[AS] ✅ Обращение #1022 · депозит\n"
                    "├ найден депозит 1537352 — переслан игроку\n"
                    "├ игрок: @nik · MelID 832846959\n"
                    "└ карточка: открыть")
    kinds = [e["_"] for e in entities]
    assert kinds == ["MessageEntityBold", "MessageEntityCode", "MessageEntityCode", "MessageEntityTextUrl"]
    assert entities[-1]["url"] == "https://t.me/c/3920797117/55"
    bold = entities[0]
    assert text.encode("utf-16-le")[: bold["length"] * 2].decode("utf-16-le") == "[AS] ✅ Обращение #1022 · депозит"


def test_a_person_without_a_username_is_a_link_to_the_profile() -> None:
    text, entities = card("RM", "Роль изменена").row("кто", User(42)).render()
    assert text.endswith("└ кто: 42")
    assert entities[-1] == {"_": "MessageEntityTextUrl", "offset": len("[RM] Роль изменена\n└ кто: "), "length": 2,
                            "url": "tg://user?id=42"}


def test_a_routine_card_has_no_emoji_and_a_basic_group_no_link() -> None:
    text, entities = card("SS", "Проверка границ начата").row("сообщение", Msg("x", -5030236117, 1)).render()
    assert text.startswith("[SS] Проверка") and all(e["_"] != "MessageEntityTextUrl" for e in entities)


def test_a_plain_text_becomes_a_card_of_its_module() -> None:
    c = as_card("SS: проверка границ начата — чатов 189", logcard.INFO)
    assert c.module == "SS" and c.plain() == "[SS] Проверка границ начата — чатов 189"
    assert as_card("Конфигурация перезагружена").module == "Ядро"
    notice = as_card("orders: Новый банк — «X»\nответьте", logcard.NOTICE)
    assert notice.plain() == "[Orders] ⚠️ Новый банк — «X»\n└ ответьте"
    assert [type(p) for p in auto("команда /obx reset 1234567 готово")] == [str, Code, str, Code, str]
