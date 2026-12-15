-- orders (customer 2026-12-11, D-ORDERS-21): the Google sheet of the kassas, read every 60 min - the kassa, its manager
-- and its cashier (ID TG). Here only what the sheet says (replaced at every read); from it:
--   orders_cassa.manager - the manager of a kassa with the same name (the key of orders_cassa_names);
--   the kassa and the manager of a cashier for the bot (D-BOT-8), cashiers of Polygon included.
-- Roles and the activity of kassas from the sheet (the step 2 of D-ORDERS-20) are not done here.

CREATE TABLE orders_cassa_sheet (
    row_no      integer     NOT NULL,              -- the row of the sheet (2 - the first after the header)
    tab         text        NOT NULL,              -- the sheet tab
    structure   text,                              -- «Структура»: geo and currency
    epos        text,                              -- «Касса»
    name        text        NOT NULL,              -- «Название кассы»
    manager     text,                              -- «Менеджер»
    city        text,
    cashier_tg  bigint,                            -- «ID TG»
    cassa_id    integer,                           -- the kassa of orders with this name, if any
    synced_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tab, row_no)
);
CREATE INDEX orders_cassa_sheet_tg ON orders_cassa_sheet (cashier_tg);
