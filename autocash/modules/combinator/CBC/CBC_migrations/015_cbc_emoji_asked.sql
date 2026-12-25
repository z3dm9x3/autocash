-- «Добавить источник» with custom emoji (D-CBC-24): their whole sets go to CBC Bank; the site tells when it is done.
CREATE TABLE cbc.emoji_asked (
    document_id bigint      PRIMARY KEY,          -- the custom emoji that was sent
    author      bigint      NOT NULL,
    asked_at    timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz,                      -- NULL: still to be read
    title       text,                             -- its set
    got         integer,                          -- how many emoji of the set have a picture, of how many
    total       integer,
    error       text
);
