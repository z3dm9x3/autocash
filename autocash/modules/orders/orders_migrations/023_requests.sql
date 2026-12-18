-- orders: requests to players (customer 2026-12-18, D-ORDERS-28; orders_readme.md «Реквесты»).
-- A person of the staff (casher and higher) answers a message of an order with «видео», «выписка», «чек», «почта»,
-- «разделение чека», «реквизиты»: one row per type. The watchdog (periodic of orders) sends the player the template:
-- Autosup (a DM of a pool account), else Informator (/send_to_user), the bot besides. The state lives here: a restart
-- goes on from it.
CREATE TABLE orders_requests (
    id           bigserial   PRIMARY KEY,
    kind         text        NOT NULL CHECK (kind IN ('dep', 'ww')),
    order_id     text        NOT NULL,              -- dep: Deposit ID; ww: «<chat>:<main msg>» (orders_ww_main)
    type         text        NOT NULL CHECK (type IN ('video', 'statement', 'receipt', 'mail', 'split_receipt',
                                                      'requisites')),
    status       text        NOT NULL DEFAULT 'requested'
                 CHECK (status IN ('requested', 'sending', 'waiting', 'done', 'failed')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    requested_by bigint      NOT NULL,              -- TGID of the person who asked
    chat_id      bigint      NOT NULL,              -- the group of the order message
    msg_id       bigint      NOT NULL,              -- the order message answered (numbered as `seen_by` sees it)
    seen_by      bigint      NOT NULL,              -- the account of the pool that got the answer: it puts the 🕊️
    tg_id        bigint,                            -- the author of the order (the first target)
    sent_via     text,                              -- as:<account> | info
    sent_to      bigint,                            -- TGID the template went to
    sent_at      timestamptz,
    closed_at    timestamptz,
    -- the current try of the watchdog: the channel, the dedup key of its task, when it was made
    try_via      text,
    try_key      text,
    try_to       bigint,
    try_at       timestamptz,
    tried        jsonb       NOT NULL DEFAULT '[]', -- channels tried: ["as:<account>:<tg>", "info"]
    bot          boolean,                           -- the bot leg: NULL not looked at, true sent, false no dialog
    dove_at      timestamptz,                       -- the 🕊 is known on the message: from then its loss closes
    note         text                               -- why failed
);
-- One active request of a type per order: a repeat changes nothing (ON CONFLICT DO NOTHING).
CREATE UNIQUE INDEX orders_requests_active ON orders_requests (kind, order_id, type)
    WHERE status IN ('requested', 'sending', 'waiting');
CREATE INDEX orders_requests_msg ON orders_requests (chat_id, msg_id);
CREATE INDEX orders_requests_open ON orders_requests (status) WHERE status IN ('requested', 'sending');

CREATE OR REPLACE VIEW orders_v_requests AS SELECT * FROM orders_requests;
