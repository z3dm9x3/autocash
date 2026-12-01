-- CBC: /cbc text list, /cbc deltext, /cbc list, /cbc del (D-CBC-9).

-- The number of a template is given by CBC: the smallest free one, so a deleted number is used again.
ALTER TABLE cbc.texts ALTER COLUMN id DROP DEFAULT;
DROP SEQUENCE IF EXISTS cbc.texts_id_seq;

-- Deleted templates: numbers are used again, so old reports keep their meaning here. Not shown in Telegram.
CREATE TABLE cbc.texts_deleted (
    id          bigserial PRIMARY KEY,
    text_id     int NOT NULL,                     -- the number it had
    plain       text NOT NULL,
    entities    jsonb NOT NULL DEFAULT '[]',
    links       int NOT NULL DEFAULT 0,
    chat_id     bigint NOT NULL,
    src_msg     bigint NOT NULL,
    author      bigint NOT NULL,
    created_at  timestamptz NOT NULL,
    deleted_at  timestamptz NOT NULL DEFAULT now(),
    deleted_by  bigint NOT NULL
);

-- A run taken out of the queue by /cbc del.
ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_state_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_state_check
    CHECK (state IN ('wait', 'queued', 'done', 'failed', 'cancelled'));
