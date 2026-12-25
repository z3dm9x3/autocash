"""Variants of the player texts of AS 1.5 / botsup (D-AS-43): one player does not get a text of a stage again while
there are unseen ones; every variant keeps the facts and the placeholders of the stage's own text; the instructions
have no variants."""

from __future__ import annotations

import re
from typing import Any

import pytest

from autocash.modules.autosup_1_5 import AS_variants
from autocash.modules.autosup_1_5.AS_tests.AS_test_dop30 import as15_app
from tests.conftest import AppFactory
from tests.fake_telegram.server import FakeTelegram

# The facts of a text: placeholders, @bots, numbers, PDF, «Заявка #…», the 4-digit code.
_FACT = re.compile(r"\{\w+\}|@\w+|\d+|PDF|«Заявка #…»|четырехзначн")
INSTRUCTIONS = ("HOW2DOP-INSTR", "HOW2WW-INSTR")


def facts(text: str) -> set[str]:
    return set(_FACT.findall(text))


def test_choose_takes_unseen_then_starts_again_without_the_last() -> None:
    variants = ["a", "b", "c", "d"]
    seen: list[str] = []
    for _ in range(4):
        text, again = AS_variants.choose(variants, seen)
        assert not again and text not in seen
        seen.insert(0, text)
    for _ in range(50):  # a new round never starts with the text shown last
        text, again = AS_variants.choose(variants, seen)
        assert again and text != seen[0]


@pytest.fixture
def fixed_variants() -> None:
    """The real choice here (the conftest one gives the first variant)."""


@pytest.fixture
def cfg(config: dict[str, Any]) -> dict[str, Any]:
    config["modules"] = {"role_manager": {}, "players": {}, "orders": {},
                         "autosup_1_5": {"config": {"accounts": [111]}}}
    return config


async def test_variants_keep_the_facts_and_the_instructions_have_none(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    _, mod = await as15_app(app_factory, fake, cfg)
    d = mod.directory
    assert d.variants, "as15_variants is empty"
    for code in INSTRUCTIONS:
        assert code not in d.variants
    for code, extra in d.variants.items():
        stage = d.stages[code]
        own = [str(t) for t in (stage.params.get("texts") or [stage.params["text"]])]
        assert len(own) + len(extra) >= 4, f"{code}: too few variants"
        for text in extra:
            assert facts(text) == facts(own[0]), f"{code}: {text!r} lost or added a fact"
            assert text not in own


async def test_one_player_sees_every_variant_before_a_repeat(
        app_factory: AppFactory, fake: FakeTelegram, cfg: dict[str, Any]) -> None:
    app, mod = await as15_app(app_factory, fake, cfg)
    stage = mod.directory.stages["DOP<30-FACT"]
    texts = [str(stage.params["text"]), *mod.directory.variants["DOP<30-FACT"]]
    got = [await AS_variants.pick(app.db.pool, 7001, stage.code, texts) for _ in texts]
    assert sorted(got) == sorted(texts)  # a full round: no repeats
    other = await AS_variants.pick(app.db.pool, 7002, stage.code, texts)  # another player - own round
    assert other in texts
    nxt = await AS_variants.pick(app.db.pool, 7001, stage.code, texts)  # the second round: not the last one first
    assert nxt != got[-1]
    assert await app.db.pool.fetchval("SELECT count(*) FROM as15_seen WHERE tg_id = 7001") == 1
