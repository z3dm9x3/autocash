"""orders: the contract for other modules (TZ-15, D-ARCH-4) - the only file of orders another module imports.

The cashiers of a kassa (`cashiers`, orders_match), the kassa by its name (`find_kassa`, ORS), the name of a media
type of a card (`media_name`), the settlement of the people of the cards at the end of a scan (`settle_cards`).
Read: the views orders_v_* (knowledge/contracts.md). SQL: orders_take_card, orders_set_appeal_flag, orders_parse …
"""

from autocash.modules.orders.orders_live import media_name
from autocash.modules.orders.orders_match import cashiers
from autocash.modules.orders.orders_settle import settle_cards
from autocash.modules.orders.ORS.ORS_stat import find_kassa

__all__ = ["cashiers", "find_kassa", "media_name", "settle_cards"]
