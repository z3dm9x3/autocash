"""IF: the list of players typed in the bot (D-IF-1): the numbers, MelID before TGID."""

from __future__ import annotations

from autocash.modules.informator import IF_players as P


def test_tokens() -> None:
    assert P.tokens("12345, 7772\n999") == ["12345", "7772", "999"]
    assert P.tokens("1 537 287; 42") == ["1537287", "42"]  # spaces of thousands stay inside a number
    assert P.tokens("1111 2222 3333 1111") == ["1111", "2222", "3333"]  # not thousands: separate numbers, repeats go
    assert P.tokens("ID: 555, #77, привет, 8.") == ["555", "77", "8"]
    assert P.tokens("") == [] and P.tokens("нет цифр") == []
