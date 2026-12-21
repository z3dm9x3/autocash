"""FC: pure parts - tags, counted time, marks, the median, texts (D-FC-1, D-FC-5, D-FC-6)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from autocash.modules.focus import FC_text as T

MSK = ZoneInfo("Europe/Moscow")
COUNTED = T.Window.parse("11:05-23:55")
SHIFT = T.Window.parse("11:00-23:00")


def msk(day: int, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(2026, 11, day, hh, mm, ss, tzinfo=MSK).astimezone(UTC)


def test_tags_by_username_entity_plain_text_and_mention_by_name() -> None:
    names = {111: "acc111", 112: "dmitry_rucash"}
    pool = {111, 112, 113}
    text = "привет @Dmitry_RuCash глянь"
    assert T.tagged(text, [{"_": T.MENTION, "offset": 7, "length": 14}], pool, names) == [112]
    assert T.tagged("🔥 @acc111", None, pool, names) == [111]  # no entity: the plain text
    assert T.tagged("Иван", [{"_": T.MENTION_NAME, "offset": 0, "length": 4, "user_id": 113}], pool, names) == [113]
    assert T.tagged("@acc111 и @dmitry_rucash", None, pool, names) == [111, 112]
    assert T.tagged("@someone else, mail a@acc111.ru", None, pool, names) == []
    assert T.tagged("Иван", [{"_": T.MENTION_NAME, "offset": 0, "length": 4, "user_id": 999}], pool, names) == []


def test_counted_time_runs_only_in_the_window() -> None:
    assert T.counted_s(msk(27, 3, 12), msk(27, 11, 6), COUNTED, MSK) == 60  # the customer's example: 1 minute
    assert T.counted_s(msk(27, 12, 0), msk(27, 12, 3, 30), COUNTED, MSK) == 210
    # 23:34 -> 11:06 next day: 21 minutes to 23:55, then 1 minute from 11:05.
    assert T.counted_s(msk(27, 23, 34), msk(28, 11, 6), COUNTED, MSK) == 22 * 60
    assert T.counted_s(msk(27, 2, 0), msk(27, 4, 0), COUNTED, MSK) == 0


def test_marks() -> None:
    noon = msk(27, 12, 0)
    assert [T.mark_of(s, noon, COUNTED, MSK) for s in (0, 59, 60, 119, 120, 299, 300, 599, 600, 900, 901)] == [
        T.BOLT, T.BOLT, T.GREEN, T.GREEN, T.YELLOW, T.YELLOW, T.ORANGE, T.ORANGE, T.RED, T.RED, T.SKULL]
    assert T.mark_of(0, msk(27, 4, 0), COUNTED, MSK) == T.BLUE  # answered outside the counted window
    assert T.mark_of(0, msk(27, 23, 56), COUNTED, MSK) == T.BLUE


def test_the_median_skips_blue_robot_missed_and_deleted() -> None:
    assert T.median_s([(T.GREEN, 70), (T.BLUE, 0), (T.ROBOT, 5000), (T.YELLOW, 200), (None, None)]) == 135
    assert T.median_s([(T.ROBOT, 10), (T.BLUE, 0)]) is None
    assert T.median_s([(T.GREEN, 70), (T.MISSED, 5000), (T.DELETED, 9000)]) == 70
    assert T.median_s([(T.MISSED, None), (T.DELETED, None)]) is None
    assert {T.MISSED, T.DELETED} <= T.NOT_IN_MEDIAN and T.EMOJI[T.MISSED] == "💀" and T.EMOJI[T.DELETED] == "✅"


def test_the_last_shift_that_is_over() -> None:
    assert T.last_over(msk(27, 23, 54), COUNTED, MSK) == date(2026, 11, 26)  # 23:55: still counted
    assert T.last_over(msk(27, 23, 55), COUNTED, MSK) == date(2026, 11, 27)
    assert T.last_over(msk(28, 3, 0), COUNTED, MSK) == date(2026, 11, 27)
    assert T.last_over(msk(28, 3, 0), T.Window.parse("00:00-24:00"), MSK) == date(2026, 11, 27)


def test_shift_and_slots() -> None:
    assert T.shift_of(msk(27, 10, 59), SHIFT, MSK) == date(2026, 11, 27)
    assert T.shift_of(msk(27, 22, 59), SHIFT, MSK) == date(2026, 11, 27)
    assert T.shift_of(msk(27, 23, 34), SHIFT, MSK) == date(2026, 11, 28)  # after the shift: the next board
    assert T.slot_now(msk(27, 10, 59), SHIFT, 4, MSK) is None
    assert T.slot_now(msk(27, 11, 0), SHIFT, 4, MSK) == (date(2026, 11, 27), 0)
    assert T.slot_now(msk(27, 15, 1), SHIFT, 4, MSK) == (date(2026, 11, 27), 1)
    assert T.slot_now(msk(27, 22, 59), SHIFT, 4, MSK) == (date(2026, 11, 27), 2)
    assert T.slot_now(msk(27, 23, 0), SHIFT, 4, MSK) is None


def test_notice_text_and_link() -> None:
    text, ents = T.notice("Нужна помощь {role} в {group}!", "кассиру", "Blade 🔥 DOP", "https://t.me/c/1/2")
    assert text == "Нужна помощь кассиру в Blade 🔥 DOP!"
    assert ents == [{"_": T.TEXT_URL, "offset": 23, "length": T.units("Blade 🔥 DOP"), "url": "https://t.me/c/1/2"}]
    text, _ = T.notice("Нужна помощь {role} в {group}!", None, "Blade DOP", None)
    assert text == "Нужна помощь в Blade DOP!"
    assert T.message_link(-1001234567890, 55) == "https://t.me/c/1234567890/55"
    assert T.message_link(-4567, 55) is None


def test_board_lines_links_and_median() -> None:
    lines = [
        T.Line("Blade DOP", msk(27, 12, 1), "https://t.me/c/1/1", T.GREEN, 75),
        T.Line("Hermes [ww]", msk(27, 12, 5), "https://t.me/c/1/2", None, None),
        T.Line("Top pay", msk(27, 12, 9), None, T.ROBOT, 4000),
        T.Line("Ночь", msk(27, 3, 0), "https://t.me/c/1/4", T.BLUE, 0),
        T.Line("Pulpy", msk(27, 13, 0), "https://t.me/c/1/5", T.YELLOW, 200),
    ]
    text, ents = T.board(date(2026, 11, 27), lines, MSK)
    assert text.splitlines() == [
        "Список обращений за 27.11.2026:",
        "1. Blade DOP 12:01 — 1 мин 🟢",
        "2. Hermes [ww] 12:05 — ⏳",
        "3. Top pay 12:09 — 🤖",
        "4. Ночь 03:00 — <1 мин 🔵",
        "5. Pulpy 13:00 — 3 мин 🟡",
        "",
        "Среднее время реакции — 2 минуты (🟡)",
        "Пропущено: 0",
    ]
    assert [e["url"] for e in ents] == ["https://t.me/c/1/1", "https://t.me/c/1/2", "https://t.me/c/1/4",
                                       "https://t.me/c/1/5"]
    raw = text.encode("utf-16-le")
    first = ents[0]
    assert raw[first["offset"] * 2:(first["offset"] + first["length"]) * 2].decode("utf-16-le") == \
        "1. Blade DOP 12:01 — 1 мин 🟢"
    empty, _ = T.board(date(2026, 11, 27), [], MSK)
    assert empty.endswith("Среднее время реакции — нет ответов\nПропущено: 0")


def test_board_missed_and_deleted_lines() -> None:
    lines = [
        T.Line("Blade DOP", msk(27, 12, 1), "https://t.me/c/1/1", T.MISSED, None),
        T.Line("Hermes", msk(27, 12, 5), None, T.DELETED, None),
        T.Line("Pulpy", msk(27, 13, 0), None, T.GREEN, 70),
        T.Line("Top pay", msk(27, 14, 0), None, T.MISSED, None),
    ]
    text, _ = T.board(date(2026, 11, 27), lines, MSK)
    assert text.splitlines()[1:] == [
        "1. Blade DOP 12:01 — 💀",
        "2. Hermes 12:05 — ✅",
        "3. Pulpy 13:00 — 1 мин 🟢",
        "4. Top pay 14:00 — 💀",
        "",
        "Среднее время реакции — 1 минута (🟢)",
        "Пропущено: 2",
    ]


def test_removed_pool_usernames_and_the_watch_list_names() -> None:
    pool, names = {111, 112}, {111: "acc111", 112: "Dmitry_rucash"}
    assert T.tagged("@acc111 и @dmitry_rucash", None, pool, names, frozenset({"acc111"})) == [112]
    assert T.tagged("Иван", [{"_": T.MENTION_NAME, "offset": 0, "length": 4, "user_id": 111}], pool, names,
                    frozenset({"acc111"})) == []
    names_set = frozenset({"newbie_one"})
    assert T.tagged_names("@Newbie_One, @other", None, names_set) == ["newbie_one"]
    assert T.tagged_names("x", [{"_": T.MENTION, "offset": 0, "length": 1}], names_set) == []
    assert T.tagged_names("mail a@newbie_one.ru", None, names_set) == []
