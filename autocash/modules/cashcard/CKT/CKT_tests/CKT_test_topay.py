"""CK: 💯 / 👎 on the [ДЕПОЗИТ ТРЕУГОЛЬНИК] card of Top Pay by the result of the deposit in orders (D-CK-12)."""

from __future__ import annotations

from typing import Any

from autocash.core.app import App
from autocash.modules.cashcard.CK_tests.CK_test_cashcard import BOT, ck_app
from tests.conftest import ACCOUNT, AppFactory
from tests.fake_telegram.server import FakeTelegram
from tests.helpers import wait_for

TOPAY = -1001000000621


async def deposit(app: App, fake: FakeTelegram, dep: int, status: str, method: str = "Top Pay  1 500",
                  final: str = "now()") -> int:
    """A Top Pay deposit known to orders with its triangle and its receipt card; returns the id of the triangle."""
    triangle = fake.post(TOPAY, BOT, f"[ДЕПОЗИТ ТРЕУГОЛЬНИК]\nDeposit ID: {dep}")
    receipt = fake.post(TOPAY, BOT, f"[ДЕПОЗИТ]\nDeposit ID: {dep}", media_type="document", file_name=f"{dep}.pdf")
    msg_id = triangle.id_for(ACCOUNT)
    pool = app.db.pool
    for card, kind in ((triangle, "request"), (receipt, "receipt")):
        await pool.execute(
            "INSERT INTO orders_deposit_messages (chat_id, msg_id, deposit_id, kind, message_date, fields, source) "
            "VALUES ($1, $2, $3, $4, now(), '{}', 'test')", TOPAY, card.id_for(ACCOUNT), dep, kind)
    await pool.execute(
        f"INSERT INTO orders_deposits (deposit_id, chat_id, status, amount, method, receipt_at, final_at, updated_at) "
        f"VALUES ($1, $2, $3, 1500, $4, now(), {final}, now())", dep, TOPAY, status, method)
    return msg_id


def reactions(fake: FakeTelegram, msg_id: int) -> list[str]:
    return [e for _, chat, m, e in fake.reactions if chat == TOPAY and m == msg_id]


async def test_top_pay_success_gets_hundred_and_a_rejection_thumb_down(
        app_factory: AppFactory, fake: FakeTelegram, config: dict[str, Any]) -> None:
    fake.add_chat(TOPAY, "supergroup", "Top pay #1 DOP", members=(ACCOUNT,))
    app = await ck_app(app_factory, fake, config)
    ok = await deposit(app, fake, 1559001, "success")
    bad = await deposit(app, fake, 1559002, "rejected")
    cancelled = await deposit(app, fake, 1559003, "cancelled")
    other = await deposit(app, fake, 1559004, "success", method="[СБП] Pulpy 2 000 - 500 000")
    old = await deposit(app, fake, 1559005, "success", final="now() - interval '1 day'")  # before the switch on
    await wait_for(lambda: reactions(fake, ok) == ["💯"] and reactions(fake, bad) == ["👎"], timeout=30,
                   what="💯 on the approved, 👎 on the rejected")

    # Approved, then rejected by the cashier: the reaction becomes 👎.
    await app.db.pool.execute("UPDATE orders_deposits SET status = 'rejected', updated_at = now() "
                              "WHERE deposit_id = 1559001")
    await wait_for(lambda: reactions(fake, ok) == ["💯", "👎"], timeout=30, what="💯 -> 👎")
    await app.idle()
    assert reactions(fake, cancelled) == reactions(fake, other) == reactions(fake, old) == []
    assert reactions(fake, bad) == ["👎"]  # once
    assert {m for _, c, m, _ in fake.reactions if c == TOPAY} == {ok, bad}  # the receipt cards get none (D-CK-22)
    rows = {r["deposit_id"]: r["emoji"] for r in await app.db.pool.fetch("SELECT * FROM ck_topay")}
    assert rows == {1559001: "👎", 1559002: "👎"}
