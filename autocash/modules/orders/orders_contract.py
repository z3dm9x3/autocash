"""orders: the contract for other modules (TZ-15, D-ARCH-4) - the only file of orders another module imports.

The cashiers of a kassa (`cashiers`, orders_match), the kassa by its name (`find_kassa`, ORS), the name of a media
type of a card (`media_name`), the settlement of the people of the cards at the end of a scan (`settle_cards`), the
sheet of the kassas out of turn (`refresh_sheet`, the bot), the
board of /stat for every kassa (`ORS_board`, `stat_card`; the site autocash/web/kassa_site).
The search of an order by its number, code or link (`find_orders`, `distinct_orders`, `Order`; D-ORDERS-30).
Read: the views orders_v_* (knowledge/contracts.md). SQL: orders_take_card, orders_set_appeal_flag, orders_parse …
"""

from autocash.modules.orders.orders_live import media_name
from autocash.modules.orders.orders_match import cashiers
from autocash.modules.orders.orders_search import Order
from autocash.modules.orders.orders_search import distinct as distinct_orders
from autocash.modules.orders.orders_search import find as find_orders
from autocash.modules.orders.orders_settle import settle_cards
from autocash.modules.orders.orders_sheet import refresh as refresh_sheet
from autocash.modules.orders.ORS import ORS_board
from autocash.modules.orders.ORS.ORS_stat import find_kassa
from autocash.modules.orders.ORS.ORS_text import card as stat_card

__all__ = ["ORS_board", "Order", "cashiers", "distinct_orders", "find_kassa", "find_orders", "media_name",
           "refresh_sheet", "settle_cards", "stat_card"]
