"""CBC contests: the first emoji, the winners, the random cut, the text (CBC_contest.py, D-CBC-17)."""

from __future__ import annotations

import random

from autocash.modules.combinator.CBC.CBC_contest import build, first_emoji, pick, winners_of
from autocash.modules.combinator.CBC.CBC_text import span, units

START = "{e}Это начало конкурса!{e}"
FINAL = "{e}Это конец конкурса!{e}\nПобедители:\n{winners}"


def test_the_first_emoji_of_a_start_post() -> None:
    assert first_emoji("🎉🔥 конкурс", []) == ("🎉", None)
    assert first_emoji("Старт 👍🏽!", []) == ("👍🏽", None)  # with its skin tone
    assert first_emoji("👨‍👩‍👧 семья", []) == ("👨‍👩‍👧", None)  # joined by ZWJ: one emoji
    assert first_emoji("🇷🇺 флаг", []) == ("🇷🇺", None)
    assert first_emoji("❤️ сердце", []) == ("❤️", None)
    assert first_emoji("только текст 123", []) is None and first_emoji("", None) is None
    custom = {"_": "MessageEntityCustomEmoji", "offset": units("Старт "), "length": 2, "document_id": 777}
    text = "Старт 🔥 и 🎉"
    assert first_emoji(text, [custom]) == ("🔥", {**custom, "offset": 0})  # a custom emoji keeps its entity
    plain_first = {"_": "MessageEntityCustomEmoji", "offset": units("🎉 и "), "length": 2, "document_id": 5}
    assert first_emoji("🎉 и 🔥", [plain_first]) == ("🎉", None)  # the first one is a plain emoji


def test_the_winners_are_the_lines_of_numbers() -> None:
    assert winners_of("Победители:\n111111\n 2222 \nкто-то\n3333\n") == ["111111", "2222", "3333"]
    assert winners_of("🎉") == [] and winners_of("") == []


def test_a_long_list_is_cut_at_random_and_keeps_its_order() -> None:
    winners = [str(1000 + i) for i in range(60)]
    chosen = pick(winners, 45)
    assert len(chosen) == 45 and len(set(chosen)) == 45 and chosen == sorted(chosen)  # the order of the list
    assert set(chosen) <= set(winners)
    assert pick(winners[:45], 45) == winners[:45] and pick(winners[:3], 45) == winners[:3]  # not longer: all
    seen = {tuple(pick(winners, 45, random.Random(seed))) for seed in range(5)}
    assert len(seen) > 1  # it is random


def test_the_texts_of_the_target_posts() -> None:
    text, ents = build(START, "🎉", None)
    assert (text, ents) == ("🎉Это начало конкурса!🎉", [])
    entity = {"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 9}
    text, ents = build(FINAL, "🔥", entity, ["111111", "2222"])
    assert text == "🔥Это конец конкурса!🔥\nПобедители:\n111111\n2222"
    assert [span(text, e) for e in ents] == ["🔥", "🔥"] and all(e["document_id"] == 9 for e in ents)
