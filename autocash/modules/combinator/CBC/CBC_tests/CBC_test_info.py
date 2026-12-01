"""CBC: the instructions of /cbc info (CBC_info.py, D-CBC-15)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from autocash.modules.combinator.CBC.CBC_info import BOLD, TOPICS, answer, menu, topic
from autocash.modules.combinator.CBC.CBC_text import (
    CODE,
    INFO,
    TELEGRAM_LIMIT,
    Order,
    parse,
    span,
    units,
)

MSK = "Europe/Moscow"
NOW = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)


def codes(text: str, entities: list[dict[str, Any]]) -> list[str]:
    return [span(text, e) for e in entities if e["_"] == CODE]


def test_the_command_asks_for_the_menu_or_for_one_instruction() -> None:
    assert parse("/cbc info", NOW, MSK) == Order(INFO)
    assert parse("/cbc INFO  W", NOW, MSK) == Order(INFO, topic="w")
    assert parse("/cbc info time", NOW, MSK).topic == "time"


def test_the_menu_lists_every_instruction_with_its_command_in_monospace() -> None:
    text, ents = menu()
    assert codes(text, ents)[:-1] == [f"/cbc info {key}" for key in TOPICS]  # the last one is /cbc help
    for key, (title, _) in TOPICS.items():
        assert f"/cbc info {key} — {title}" in text
    assert units(text) <= TELEGRAM_LIMIT


def test_every_command_in_the_instructions_is_a_real_command() -> None:
    """A manager copies these commands as they are: each one must be understood by the module."""
    pages = [menu(), *(topic(key) for key in TOPICS)]
    seen = 0
    for page in pages:
        assert page is not None
        text, ents = page
        assert units(text) <= TELEGRAM_LIMIT and "`" not in text
        for command in codes(text, ents):
            assert command.startswith("/cbc")
            parse(command, NOW, MSK)  # raises CommandError when the example is wrong
            seen += 1
    assert seen > 25


def test_an_instruction_has_a_bold_title_and_steps() -> None:
    found = topic("w")
    assert found is not None
    text, ents = found
    title = TOPICS["w"][0]
    assert ents[0] == {"_": BOLD, "offset": 0, "length": units(title)} and text.startswith(title)
    assert "1." in text and "2." in text and "trg=" in text
    assert topic("nothing") is None and answer("nothing")[0].startswith("CBC: нет такой инструкции")
    assert answer(None) == menu()
