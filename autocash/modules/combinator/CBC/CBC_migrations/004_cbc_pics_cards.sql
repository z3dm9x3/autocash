-- CBC: pictures, the base group cbcdb with a card for every text and picture, «публикуем без изображения?»
-- (D-CBC-12).

-- Pictures: the number is the picId of /cbc. The picture itself is the card in the group cbcdb: a send reads
-- that message again and sends its media by a fresh file reference (D-CBC-5).
CREATE TABLE cbc.pics (
    id          int PRIMARY KEY,                  -- the smallest free number, given by CBC
    media_type  text NOT NULL,
    chat_id     bigint NOT NULL,                  -- where it was taken
    src_msg     bigint NOT NULL,
    author      bigint NOT NULL,
    how         text NOT NULL,                    -- command | forward | sent
    run_id      bigint,                           -- the run that added it
    card_chat   bigint,                           -- its card in cbcdb
    card_msg    bigint,
    info_msg    bigint,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cbc.pics_deleted (
    id          bigserial PRIMARY KEY,
    pic_id      int NOT NULL,
    media_type  text NOT NULL,
    author      bigint NOT NULL,
    how         text NOT NULL,
    created_at  timestamptz NOT NULL,
    deleted_at  timestamptz NOT NULL DEFAULT now(),
    deleted_by  bigint NOT NULL
);

-- The card of a text in cbcdb; how it was added. Texts added before the cards get theirs later ('earlier').
ALTER TABLE cbc.texts
    ADD COLUMN how       text NOT NULL DEFAULT 'command',
    ADD COLUMN card_chat bigint,
    ADD COLUMN card_msg  bigint,
    ADD COLUMN info_msg  bigint;
UPDATE cbc.texts SET how = 'earlier';

-- Runs: addpic; a post without a picture first asks (state ask); runs made by a message sent to cbcdb.
ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_kind_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_kind_check CHECK (kind IN ('addtext', 'addpic', 'post'));
ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_state_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_state_check
    CHECK (state IN ('ask', 'wait', 'queued', 'done', 'failed', 'cancelled'));
ALTER TABLE cbc.runs
    ADD COLUMN pic_id   int,                      -- post: the picture; addpic: the number it got
    ADD COLUMN how      text NOT NULL DEFAULT 'command',  -- command | forward | sent (a message to cbcdb)
    ADD COLUMN asked_at timestamptz;              -- post: «да» came; the wait for the post counts from it

-- Deletes of messages not tied to the report of a run (a command in cbcdb): a refusal is told once.
CREATE TABLE cbc.told (task_id bigint PRIMARY KEY);
