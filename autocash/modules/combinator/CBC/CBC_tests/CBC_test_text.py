"""CBC: the command, the moment of a run and the links of a template (pure functions)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from autocash.modules.combinator.CBC.CBC_text import (
    ADDTIME,
    CODE,
    DAILY,
    DEL,
    DELTEXT,
    HELP,
    LIST,
    MONTHLY,
    NULLINK,
    TELEGRAM_LIMIT,
    TEXT,
    TEXT_LIST,
    WEEKLY,
    CommandError,
    Moment,
    Order,
    When,
    ampersands,
    describe,
    fill,
    first_line,
    first_moment,
    listing,
    next_moment,
    nullify,
    parse,
    participate,
    post_link,
    replace_span,
    span,
    text_list,
    units,
    with_header,
)

MSK = "Europe/Moscow"
NOW = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)  # 12:00 in Moscow


def first(text: str, now: datetime = NOW, clocks: tuple[str, ...] | None = None) -> datetime:
    order = parse(text, now, MSK)
    assert order.when is not None
    return first_moment(order.when, clocks or order.clock or (), now, MSK)[1].at


def test_addtext_and_a_run_are_parsed() -> None:
    assert parse("/cbc addtext", NOW, MSK).kind == "addtext"
    assert parse("/cbc@somebot  ADDTEXT ", NOW, MSK).kind == "addtext"
    order = parse("/cbc 25.11 15:30 3", NOW, MSK)
    assert (order.kind, order.text_id, order.clock) == ("post", 3, ("15:30",))
    assert first("/cbc 25.11 15:30 3") == datetime(2026, 11, 25, 12, 30, tzinfo=UTC)
    assert parse("/cbc 1.12 9:05 #12", NOW, MSK).text_id == 12


def test_the_year_turns_and_a_past_moment_is_a_mistake() -> None:
    assert first("/cbc 02.01 10:00 1", datetime(2026, 12, 30, 9, 0, tzinfo=UTC)) == \
        datetime(2027, 1, 2, 7, 0, tzinfo=UTC)
    with pytest.raises(CommandError, match="уже прошло"):
        first("/cbc 25.11 11:00 1")
    assert first("/cbc 25.11 12:00 1") == NOW  # now, to the minute: sent at once
    assert first("/cbc 5.07.27 10:00 1") == datetime(2027, 7, 5, 7, 0, tzinfo=UTC)
    with pytest.raises(CommandError, match="уже прошло"):
        first("/cbc 5.07.26 10:00 1")  # the year is given: never the next one


def test_dates_of_regular_posts() -> None:
    # NOW is Wednesday 25.11.2026, 12:00 in Moscow.
    assert parse("/cbc MONDAY 15:00 1", NOW, MSK).when == When(WEEKLY, day=0)
    assert first("/cbc mon 15:00 1") == datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    assert first("/cbc wed 15:00 1") == datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # today, still ahead
    assert first("/cbc wed 11:00 1") == datetime(2026, 12, 2, 8, 0, tzinfo=UTC)  # today is gone: next week
    for token in ("28.xx", "28.XX", "28.хх", "28.ХХ", "28.xХ"):  # Latin and Russian, any case
        assert parse(f"/cbc {token} 10:00 1", NOW, MSK).when == When(MONTHLY, day=28)
    assert first("/cbc 28.xx 10:00 1") == datetime(2026, 11, 28, 7, 0, tzinfo=UTC)
    assert first("/cbc 05.хх 10:00 1") == datetime(2026, 12, 5, 7, 0, tzinfo=UTC)
    assert first("/cbc everyday 11:00 1") == datetime(2026, 11, 26, 8, 0, tzinfo=UTC)
    with pytest.raises(CommandError, match="нет такого числа"):
        parse("/cbc 32.xx 10:00 1", NOW, MSK)


def test_a_month_without_the_day_is_an_error_at_its_end() -> None:
    when = When(MONTHLY, day=31)
    moment = next_moment(when, ("10:00",), NOW, MSK)
    assert moment == Moment(datetime(2026, 11, 30, 7, 0, tzinfo=UTC), missing=True)  # November has no 31
    assert next_moment(when, ("10:00",), moment.at, MSK) == Moment(datetime(2026, 12, 31, 7, 0, tzinfo=UTC))


def test_standard_times_and_several_sends_a_day() -> None:
    for token in ("st1", "ST1", "standart1", "Standard1"):
        order = parse(f"/cbc mon {token} 2", NOW, MSK)
        assert (order.std, order.clock, order.text_id) == (1, None, 2)
    assert parse("/cbc addtime 1 15:00, 9:30,19:45 15:00", NOW, MSK) == \
        Order(ADDTIME, std=1, clock=("09:30", "15:00", "19:45"))
    with pytest.raises(CommandError, match="нет такого времени"):
        parse("/cbc addtime 1 25:00", NOW, MSK)
    clocks = ("10:00", "15:00")
    when = When(DAILY)
    a = next_moment(when, clocks, NOW, MSK)
    b = next_moment(when, clocks, a.at, MSK)  # type: ignore[union-attr]
    assert (a.at, b.at) == (datetime(2026, 11, 25, 12, 0, tzinfo=UTC),  # type: ignore[union-attr]
                            datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    assert describe(When(WEEKLY, day=2), clocks, 1) == "каждую ср st1 (10:00, 15:00)"
    assert describe(When(MONTHLY, day=28), ("15:00",), None) == "каждое 28 число 15:00"


def test_the_word_becomes_the_link_when_there_are_none() -> None:
    text = "😀 Жми УЧАСТВОВАТЬ или участвовать!"
    ents, count = participate(text, [{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 1}])
    assert count == 2 and [span(text, e) for e in ents] == ["😀", "УЧАСТВОВАТЬ", "участвовать"]
    assert ents[1]["url"] == NULLINK and fill(text, ents, "https://t.me/x/1")[2] == 2

def test_the_commands_of_templates_and_of_the_queue() -> None:
    assert parse("/cbc", NOW, MSK).kind == parse("/cbc Help", NOW, MSK).kind == HELP
    assert parse("/cbc text  list", NOW, MSK).kind == TEXT_LIST and parse("/cbc list", NOW, MSK).kind == LIST
    assert parse("/cbc text 3", NOW, MSK) == Order(TEXT, text_id=3)
    assert parse("/cbc deltext #2", NOW, MSK) == Order(DELTEXT, text_id=2)
    assert parse("/cbc del 17", NOW, MSK) == Order(DEL, run_id=17)


@pytest.mark.parametrize("text", ["/cbc 25.11 15:30", "/cbc 25.11 15:30 x", "/cbc addtext 3", "/cbc text",
                                  "/cbc del x", "/cbc list 2", "/cbc 25-11 15:30 3", "/cbcx 25.11 15:30 3"])
def test_wrong_commands(text: str) -> None:
    with pytest.raises(CommandError, match="формат"):
        parse(text, NOW, MSK)


def test_a_date_that_does_not_exist() -> None:
    with pytest.raises(CommandError, match="нет такой даты"):
        parse("/cbc 31.11 10:00 1", NOW, MSK)


def test_utf16_offsets_move_with_the_text() -> None:
    text = "😀 Жми ссылка и 🔥"  # the emoji are two units each
    assert units(text) == len(text) + 2
    link = {"_": "MessageEntityTextUrl", "offset": 7, "length": 6, "url": "x"}
    fire = {"_": "MessageEntityCustomEmoji", "offset": 16, "length": 2, "document_id": 5368324170671202286}
    bold = {"_": "MessageEntityBold", "offset": 0, "length": 18}
    assert span(text, link) == "ссылка" and span(text, fire) == "🔥"
    new, ents = replace_span(text, [link, fire, bold], 7, 6, "ссылку")
    assert new == text.replace("ссылка", "ссылку") and ents[1]["offset"] == 16 and ents[2]["length"] == 18
    new, ents = replace_span(text, [link, fire, bold], 7, 6, "сюда")
    assert span(new, ents[0]) == "сюда" and span(new, ents[1]) == "🔥" and ents[2]["length"] == 16


def at(text: str, part: str) -> tuple[int, int]:
    """(offset, length) of `part` in UTF-16 units."""
    return units(text[:text.index(part)]), units(part)


def test_links_become_nullink_and_then_the_post() -> None:
    text = "Привет! Это моя первая ссылка 😀 и ещё t.me/post404 тут"
    (o1, l1), (o2, l2), (o3, l3), (o4, l4) = (at(text, p) for p in ("ссылка", "😀", "t.me/post404", "тут"))
    entities = [
        {"_": "MessageEntityTextUrl", "offset": o1, "length": l1, "url": "https://t.me/post404"},
        {"_": "MessageEntityCustomEmoji", "offset": o2, "length": l2, "document_id": 777},
        {"_": "MessageEntityUrl", "offset": o3, "length": l3},
        {"_": "MessageEntityItalic", "offset": o4, "length": l4},
    ]
    plain, ents, count = nullify(text, entities)
    assert count == 2
    assert plain == "Привет! Это моя первая ссылка 😀 и ещё nullink тут"
    assert ents[0]["url"] == NULLINK and span(plain, ents[0]) == "ссылка"
    assert span(plain, ents[1]) == "😀" and ents[1]["document_id"] == 777  # the custom emoji stays as it was
    assert span(plain, ents[2]) == NULLINK and span(plain, ents[3]) == "тут"
    link = "https://t.me/c/2435298902/15"
    out, filled, replaced = fill(plain, ents, link)
    assert replaced == 2 and filled[0]["url"] == link and span(out, filled[0]) == "ссылка"
    assert span(out, filled[2]) == link and span(out, filled[3]) == "тут" and span(out, filled[1]) == "😀"
    assert entities[0]["url"] == "https://t.me/post404"  # the input is not changed


def test_a_template_without_links() -> None:
    assert nullify("просто текст", []) == ("просто текст", [], 0)
    assert fill("просто текст", [], "https://x")[2] == 0


def test_the_link_of_a_post() -> None:
    assert post_link("https://t.me/c/{channel}/{post}", -1002435298902, 15) == "https://t.me/c/2435298902/15"
    assert post_link("https://t.me/c/{channel}/{post}", 2435298902, 7) == "https://t.me/c/2435298902/7"
    assert post_link("https://t.me/{username}/{post}", -1002435298802, 9, "@mbkassarucash") ==         "https://t.me/mbkassarucash/9"


def test_the_list_of_templates_shows_first_lines_and_commands_in_monospace() -> None:
    assert first_line("Доступен СБП любойбанк без комиссии и лимитов, жми") == \
        "Доступен СБП любойбанк без комиссии и ли..."
    assert first_line("Коротко\nвторая строка") == "Коротко..." and first_line("  Всё  ") == "Всё"
    text, ents = text_list([(1, "Доступен СБП"), (2, "😀 Два")])
    assert text == 'CBC шаблоны:\n1. "Доступен СБП" /cbc text 1\n2. "😀 Два" /cbc text 2'
    assert [span(text, e) for e in ents] == ["/cbc text 1", "/cbc text 2"] and ents[0]["_"] == CODE


def test_a_long_list_ends_with_how_many_more() -> None:
    items = [(f"{n}. " + "x" * 80, f"/cbc text {n}") for n in range(1, 101)]
    text, ents = listing("head", items)
    assert units(text) <= TELEGRAM_LIMIT and text.endswith(f"… и ещё {100 - len(ents)}") and 0 < len(ents) < 100


def test_a_header_moves_the_entities_of_the_template() -> None:
    plain = "🔥 Жми ссылка"
    ents = [{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 7},
            {"_": "MessageEntityTextUrl", "offset": 7, "length": 6, "url": NULLINK}]
    text, moved = with_header("CBC шаблон №1:", plain, ents)
    assert span(text, moved[0]) == "🔥" and span(text, moved[1]) == "ссылка" and moved[0]["document_id"] == 7


def test_a_part_between_ampersands_becomes_the_link() -> None:
    text = "😀 Жми &Это ссылка& и **&жирно&** & одна"
    bold = {"_": "MessageEntityBold", "offset": units("😀 Жми &Это ссылка& и **"), "length": units("&жирно&")}
    emoji = {"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 9}
    plain, ents, count = ampersands(text, [emoji, bold])
    assert count == 2 and plain == "😀 Жми Это ссылка и **жирно** & одна"
    links = [span(plain, e) for e in ents if e["_"] == "MessageEntityTextUrl"]
    assert links == ["Это ссылка", "жирно"] and all(e["url"] == NULLINK for e in ents if "url" in e)
    assert [span(plain, e) for e in ents if e["_"] == "MessageEntityBold"] == ["жирно"]
    assert span(plain, ents[0]) == "😀" and ents[0]["document_id"] == 9
    assert ampersands("a && b & c", []) == ("a && b & c", [], 0)  # an empty pair and an & alone stay
    assert parse("/cbc COM", NOW, MSK).kind == parse("/cbc command", NOW, MSK).kind == HELP


def test_a_watcher_is_parsed() -> None:
    from autocash.modules.combinator.CBC.CBC_text import WATCH, channel_ref, matches_trigger, watch_moment
    order = parse('/cbc w @RuCash 3 2 mon 15:00 trg="Макароны дня"', NOW, MSK)
    assert (order.kind, order.channel, order.text_id, order.pic_id, order.trigger) == (
        WATCH, "@RuCash", 3, 2, "Макароны дня")
    assert order.when == When(WEEKLY, day=0) and order.clock == ("15:00",)
    assert parse("/cbc w t.me/rucash 3 now trg=макароны", NOW, MSK).delay_s == 0
    assert parse("/cbc watch -1002435298802 3 30m trg=«паста»", NOW, MSK).delay_s == 1800
    assert parse("/cbc w @rucash 3 pic4 st2 trg=x", NOW, MSK).std == 2
    with pytest.raises(CommandError, match="нужен фильтр"):
        parse("/cbc w @rucash 3 now", NOW, MSK)
    with pytest.raises(CommandError, match="без даты"):
        parse("/cbc w @rucash 3 25.11 15:00 trg=x", NOW, MSK)
    assert channel_ref("https://t.me/c/2435298802/15") == (-1002435298802, None)
    assert channel_ref("2435298802") == (-1002435298802, None) and channel_ref("t.me/RuCash") == (None, "RuCash")
    assert matches_trigger("Макароны", "сегодня МАКАРОНЫ по акции") and matches_trigger("ёлка", "ЕЛКА")
    assert not matches_trigger("макароны", "сегодня паста")
    posted = datetime(2026, 11, 25, 13, 10, tzinfo=UTC)  # Wed 16:10 Moscow
    assert watch_moment(None, ("15:00",), None, posted, MSK) == datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
    assert watch_moment(When(WEEKLY, day=0), ("15:00",), None, posted, MSK) == \
        datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    assert watch_moment(None, ("10:00", "17:00"), None, posted, MSK) == datetime(2026, 11, 25, 14, 0, tzinfo=UTC)
    assert watch_moment(None, (), 1800, posted, MSK) == datetime(2026, 11, 25, 13, 40, tzinfo=UTC)
