-- The internal error journal (TZ-00, D-ERR-1): every processing error of the core and of the modules, in detail.
-- rid: the id of the record made by the process (a record written to data\errors.pending.jsonl while PostgreSQL was
-- down is loaded later; the same rid can not come twice).
CREATE TABLE IF NOT EXISTS errors (
    id         bigserial PRIMARY KEY,
    rid        uuid        NOT NULL UNIQUE,
    at         timestamptz NOT NULL DEFAULT now(),
    source     text        NOT NULL,  -- component: uploader, buffer, queue, outbox, <module name>
    kind       text        NOT NULL,  -- the code of the kind (core/errors.py, KINDS)
    module     text,                  -- the owner module, when there is one
    account_id bigint,
    chat_id    bigint,
    msg_id     bigint,
    trace_id   uuid,
    task_id    bigint,
    error      text,                  -- class and text of the exception / Telegram code
    details    text,                  -- what was fixed, the source data (escaped), attempt N
    traceback  text
);
CREATE INDEX IF NOT EXISTS errors_at ON errors (at);
CREATE INDEX IF NOT EXISTS errors_kind_at ON errors (kind, at);

-- The daily report 00:00 (report_timezone): one row per reported day, so a restart never sends it twice and a report
-- missed while Autocash was down goes out at the next start. The journal starts today: yesterday counts as reported.
CREATE TABLE IF NOT EXISTS daily_reports (
    day     date PRIMARY KEY,
    sent_at timestamptz NOT NULL DEFAULT now(),
    errors  integer,
    text    text
);
INSERT INTO daily_reports (day, errors, text)
VALUES ((now() AT TIME ZONE 'Europe/Moscow')::date - 1, NULL, 'начало журнала ошибок')
ON CONFLICT DO NOTHING;
