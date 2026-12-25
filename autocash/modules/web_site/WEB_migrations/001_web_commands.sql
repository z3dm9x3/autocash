-- The commands typed in the search of the site of the kassas (D-WEB-10): the site adds a row, the module runs it.
CREATE TABLE web_commands (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    token      text        NOT NULL UNIQUE,       -- of one press: a repeat of the request runs nothing more
    text       text        NOT NULL,
    login      text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    state      text        NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'sent', 'done', 'refused')),
    chat_id    bigint,                            -- the group it went to
    sent_at    timestamptz,
    answer     text,                              -- the answer, or why it is refused
    done_at    timestamptz
);
CREATE INDEX web_commands_open ON web_commands (id) WHERE state IN ('new', 'sent');
