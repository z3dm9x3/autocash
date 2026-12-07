-- TS: the core of appeals and tickets and the flow of the problems (D-TS-11, customer 2026-12-02).
--   1. one status: the column `state` goes, an appeal is open while its status is one of the open ones
--      (new, in_progress, waiting_casher, waiting_player, multi, unknown_ticket); closed: done, cancelled, double,
--      reject. `is_open` is computed from the status, closed_at is written by TS_api.close.
--   2. a ticket for every appeal about a deposit or a withdrawal, made when the category is defined: category,
--      template, status and `fields` (jsonb, the fields of its template). The fields of the withdrawal flow move
--      from the appeal to the ticket (code, code_msg, order_chat, order_msg).
--   3. directories: ts_stages, ts_case_types, ts_sources.
--   4. journals: ts_journal (every change of an appeal or a ticket; replaces ts_stage_journal) and
--      ts_ticket_deposits (the deposits of a ticket).
-- Open appeals of the old flow are closed (cancelled, close_reason 'flow_v2'): the stages they stand at do not
-- exist any more.

-- ---- 3. directories ----------------------------------------------------------------------------------------------
CREATE TABLE ts_stages (
    code          text    PRIMARY KEY,
    category      text,                       -- NULL: any category
    title         text    NOT NULL,
    waits_player  boolean NOT NULL DEFAULT false  -- a request to the player: status waiting_player
);
INSERT INTO ts_stages (code, category, title, waits_player) VALUES
    ('C',             NULL,         'определение категории', false),
    ('Q',             NULL,         'передано оператору', false),
    ('CQ-actual',     NULL,         'спросили «Вопрос актуален?» (CA)', true),
    ('CE-timeout',    NULL,         'нет ответа, актуален ли вопрос (CA)', false),
    ('CA-closed',     NULL,         'вопрос не актуален: обращение закрыто (CA)', false),
    ('ID',            NULL,         'ждём MelID', true),
    ('W-code',        'withdrawal', 'ждём код вывода', true),
    ('W-date',        'withdrawal', 'вывод не найден: ждём дату заявки', true),
    ('W-order',       'withdrawal', 'заявка переслана: «Эта заявка?»', true),
    ('W-check',       'withdrawal', 'заявка подтверждена: проверка статуса', false),
    ('W-ticket',      'withdrawal', 'оператор проверяет заявку («проверяю заявку»)', false),
    ('WE-permission', 'withdrawal', 'заявка найдена, у аккаунта нет доступа к группе', false),
    ('D-receipt',     'deposit',    'ждём чек', true),
    ('D-amount',      'deposit',    'ждём сумму заявки', true),
    ('D-date',        'deposit',    'депозит не найден: ждём дату заявки', true),
    ('D-order',       'deposit',    'заявка переслана: «Эта заявка?»', true),
    ('D-check',       'deposit',    'заявка подтверждена: проверка статуса', false),
    ('DE-permission', 'deposit',    'заявка найдена, у аккаунта нет доступа к группе', false);

CREATE TABLE ts_case_types (
    code     text PRIMARY KEY,
    category text,
    title    text NOT NULL
);
INSERT INTO ts_case_types (code, category, title) VALUES
    ('Сбойчек',     'deposit',    'депозит-треугольник без чека кассы'),
    ('Завис',       'deposit',    'чек кассы есть, депозит не подтверждён'),
    ('Отказ кассы', 'deposit',    'депозит отклонён кассой'),
    ('Фейкчек',     'deposit',    'поддельный чек'),
    ('Вывод48',     'withdrawal', 'вывод дольше срока'),
    ('Деповывод',   'withdrawal', 'вывод, оплаченный депозитами'),
    ('Транзит',     NULL,         'транзит');

CREATE TABLE ts_sources (
    code  text PRIMARY KEY,
    title text NOT NULL
);
INSERT INTO ts_sources (code, title) VALUES ('L1 Chat', 'личный диалог игрока с аккаунтом пула');

-- ---- 4. journals -------------------------------------------------------------------------------------------------
CREATE TABLE ts_journal (
    id        bigserial   PRIMARY KEY,
    entity    text        NOT NULL CHECK (entity IN ('appeal', 'ticket')),
    entity_id bigint      NOT NULL,
    field     text        NOT NULL,           -- stage, status, category, class, case_type, fields.<name> ...
    before    text,
    after     text,
    actor     text        NOT NULL DEFAULT 'TS',  -- the module, or an account / operator
    msg_id    bigint,
    note      text,
    at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ts_journal_entity ON ts_journal (entity, entity_id, at);
INSERT INTO ts_journal (entity, entity_id, field, after, msg_id, note, at)
    SELECT 'appeal', appeal_id, 'stage', stage, msg_id, concat_ws(' · ', 'код ' || code, note), at
    FROM ts_stage_journal ORDER BY id;
DROP TABLE ts_stage_journal;

-- ---- 1. one status -----------------------------------------------------------------------------------------------
ALTER TABLE ts_appeals DROP CONSTRAINT IF EXISTS ts_appeals_status_check;
UPDATE ts_appeals SET status = 'cancelled', close_reason = coalesce(close_reason, 'closed')
    WHERE state = 'closed' AND status NOT IN ('done', 'cancelled', 'double', 'reject');
UPDATE ts_appeals SET status = 'cancelled', close_reason = 'flow_v2', closed_at = now(), updated_at = now()
    WHERE state = 'open';
INSERT INTO ts_journal (entity, entity_id, field, after, note)
    SELECT 'appeal', id, 'status', 'cancelled', 'закрыто обновлением флоу (D-TS-11)' FROM ts_appeals
    WHERE close_reason = 'flow_v2';
ALTER TABLE ts_appeals DROP CONSTRAINT IF EXISTS ts_appeals_stage_check;
UPDATE ts_appeals SET stage = NULL WHERE stage IS NOT NULL AND stage NOT IN (SELECT code FROM ts_stages);
ALTER TABLE ts_appeals DROP COLUMN state;
ALTER TABLE ts_appeals
    ADD CONSTRAINT ts_appeals_status_check CHECK (status IN (
        'new', 'in_progress', 'waiting_casher', 'waiting_player', 'multi', 'unknown_ticket',
        'done', 'cancelled', 'double', 'reject')),
    ADD COLUMN is_open boolean GENERATED ALWAYS AS (status NOT IN ('done', 'cancelled', 'double', 'reject')) STORED,
    ADD COLUMN source text NOT NULL DEFAULT 'L1 Chat' REFERENCES ts_sources (code),
    ADD CONSTRAINT ts_appeals_stage_fk FOREIGN KEY (stage) REFERENCES ts_stages (code),
    ADD CONSTRAINT ts_appeals_case_type_fk FOREIGN KEY (case_type) REFERENCES ts_case_types (code);
CREATE UNIQUE INDEX ts_appeals_one_open ON ts_appeals (tg_id) WHERE is_open;
CREATE INDEX ts_appeals_waiting ON ts_appeals (last_msg_at) WHERE status = 'waiting_player';

-- ---- 2. the ticket core ------------------------------------------------------------------------------------------
ALTER TABLE ts_tickets
    ADD COLUMN category text NOT NULL DEFAULT 'withdrawal' CHECK (category IN ('deposit', 'withdrawal')),
    ADD COLUMN template text NOT NULL DEFAULT 'withdrawal',
    ADD COLUMN status   text NOT NULL DEFAULT 'new',
    ADD COLUMN fields   jsonb NOT NULL DEFAULT '{}';
UPDATE ts_tickets t SET fields = jsonb_strip_nulls(jsonb_build_object(
        'code', a.ww_code, 'code_msg', a.ww_code_msg, 'order_chat', a.ww_order_chat, 'order_msg', a.ww_order_msg,
        'checked', true))
    FROM ts_appeals a WHERE a.id = t.appeal_id;
ALTER TABLE ts_appeals DROP COLUMN ww_code, DROP COLUMN ww_code_msg, DROP COLUMN ww_order_chat,
    DROP COLUMN ww_order_msg;
ALTER TABLE ts_tickets ADD CONSTRAINT ts_tickets_source_fk FOREIGN KEY (source) REFERENCES ts_sources (code);

CREATE TABLE ts_ticket_deposits (
    ticket_id  bigint      NOT NULL REFERENCES ts_tickets (id),
    deposit_id bigint      NOT NULL,          -- orders_deposits.deposit_id
    amount     numeric(16, 2),
    issued_at  timestamptz,                   -- the requisite of the withdrawal was given to it
    counted    boolean     NOT NULL DEFAULT true,
    reason     text,                          -- match: paid the withdrawal; appeal: the deposit the player confirmed
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ticket_id, deposit_id)
);
INSERT INTO ts_ticket_deposits (ticket_id, deposit_id, reason)
    SELECT id, unnest(deposit_ids), 'match' FROM ts_tickets ON CONFLICT DO NOTHING;
