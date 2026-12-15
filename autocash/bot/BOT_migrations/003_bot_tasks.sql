-- Bot (customer 2026-12-11, D-BOT-8): the tasks of the cashiers to their managers.
-- A cashier picks the kind in the bot (Запись на полигон - with a date and an hour; Создать конкурс; Другая задача -
-- with a text), the task goes as a card with buttons to the task group of the manager of his kassa (group role mgr,
-- rm_groups.manager_name = orders_cassa.manager; none - the common task group). Взять в работу / Отказать →
-- Выполнено / Отклонено.

CREATE TABLE bot_tasks (
    id           bigserial   PRIMARY KEY,
    kind         text        NOT NULL,                 -- polygon | contest | other (config `tasks`)
    cashier_tg   bigint      NOT NULL,
    cassa_id     integer,                              -- the kassa of the cashier when the task was made
    cassa_name   text,
    text         text        NOT NULL DEFAULT '',
    slot_at      timestamptz,                          -- polygon: the date and hour chosen
    chat_id      bigint,                               -- the task group the card went to
    bot_id       bigint      NOT NULL,
    status       text        NOT NULL DEFAULT 'new'
                 CHECK (status IN ('new', 'taken', 'done', 'refused', 'declined')),
    taken_by     bigint,
    taken_at     timestamptz,
    finished_by  bigint,
    finished_at  timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX bot_tasks_open ON bot_tasks (chat_id) WHERE status IN ('new', 'taken');

-- What a cashier is in the middle of: the kind chosen, waiting for the text (one per cashier).
CREATE TABLE bot_task_drafts (
    tg_id       bigint      PRIMARY KEY,
    kind        text        NOT NULL,
    slot_at     timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- The board of a task group (as the board of sup, D-CK-11): one a slot of the day, pinned; the old one is deleted when
-- the new one is delivered.
CREATE TABLE bot_boards (
    id           bigserial   PRIMARY KEY,
    chat_id      bigint      NOT NULL,
    day          date        NOT NULL,
    slot         integer     NOT NULL,
    task_id      bigint,                               -- the last task of the Outbox (send / edit)
    msg_id       bigint,
    plain        text,                                 -- the key of the list shown (without the times)
    queued_at    timestamptz,
    edits        integer     NOT NULL DEFAULT 0,
    attempt      integer     NOT NULL DEFAULT 0,
    delete_task  bigint,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chat_id, day, slot)
);
