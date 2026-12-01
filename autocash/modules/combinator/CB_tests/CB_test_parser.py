"""CB: the grammar of /cb (CB_parser.py, CB_readme.md "Грамматика"). Pure, no database."""

from __future__ import annotations

import pytest

from autocash.modules.combinator.CB_parser import ParseError, Plan, Source, Step, describe, parse


def test_the_first_task_forward_and_answer_with_a_text() -> None:
    plan = parse("/cb to:@mbkassa_rucash_bot fwd reply:/mailing")
    assert plan == Plan("@mbkassa_rucash_bot", None, (Step("fwd", source=Source("reply")), Step("reply", "/mailing")))
    assert describe(plan) == "fwd → reply «/mailing»"


def test_parameters_go_anywhere_steps_keep_their_order() -> None:
    a = parse("/cb fwd reply:/mailing to:@mbkassa_rucash_bot from:111")
    b = parse("/cb from:111 fwd to:@mbkassa_rucash_bot reply:/mailing")
    assert a == b and a.sender == 111
    assert [s.verb for s in parse("/cb to:1 send:a reply:b send:c").steps] == ["send", "reply", "send"]


@pytest.mark.parametrize(("value", "to"), [
    ("@Some_bot", "@Some_bot"), ("t.me/some_bot", "@some_bot"), ("https://t.me/some_bot", "@some_bot"),
    ("5001", 5001), ("-1001000000002", -1001000000002),
])
def test_receivers(value: str, to: int | str) -> None:
    assert parse(f"/cb to:{value} send:x").to == to


@pytest.mark.parametrize(("value", "src"), [
    ("next", Source("next")),
    ("db:42", Source("db", msg_id=42)),
    ("https://t.me/c/1000000002/77", Source("link", chat_id=-1001000000002, msg_id=77)),
    ("t.me/c/1000000002/5/77", Source("link", chat_id=-1001000000002, msg_id=77)),  # a topic
    ("t.me/news_chan/9", Source("link", username="@news_chan", msg_id=9)),
])
def test_sources_of_fwd(value: str, src: Source) -> None:
    assert parse(f"/cb to:@a_bot fwd:{value}").steps[0].source == src


def test_quoted_texts_keep_spaces_and_the_text_is_not_interpreted() -> None:
    plan = parse('/cb to:@a_bot send:"привет всем" reply:«/start now» send:“x y”')
    assert [s.text for s in plan.steps] == ["привет всем", "/start now", "x y"]
    assert parse("/cb@autocash_bot to:@a_bot send:hi").steps == (Step("send", "hi"),)


@pytest.mark.parametrize(("text", "error"), [
    ("/cb", "нет получателя"),
    ("/cb to:@a_bot", "нет шагов"),
    ("/cb fwd", "нет получателя"),
    ("/cb to:@a_bot reply:x", "отвечать не на что"),
    ("/cb to:@a_bot send:", "нужен текст"),
    ("/cb to:@a_bot send", "нужен текст"),
    ("/cb to:@a_bot to:@b_bot send:x", "to: указан дважды"),
    ("/cb to:@a_bot from:abc send:x", "from: ожидается ID"),
    ("/cb to:@a_bot wait:5 send:x", "неизвестный ключ «wait»"),
    ("/cb to:@a_bot send:\"x", "не закрыта кавычка"),
    ("/cb to:@a_bot !answer", "непонятный аргумент «!answer»"),
    ("/cb to:a send:x", "to: ожидается"),
    ("/cb to:@a_bot fwd:somewhere", "fwd: ожидается"),
    ("/cb to:@a_bot fwd:next fwd:next", "только один раз"),
])
def test_mistakes_are_named(text: str, error: str) -> None:
    with pytest.raises(ParseError, match=error):
        parse(text)
