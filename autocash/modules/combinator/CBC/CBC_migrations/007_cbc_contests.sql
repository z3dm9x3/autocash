-- CBC: contests (D-CBC-17). A post of the source channel (rucash 5) - the start (a picture and an emoji) or the
-- final (a picture and the winners) - goes to the target channel (rucash 4) in `delay_s`, then to the bot with
-- `command` as an answer to it.

-- One contest: open from its start to its final; one open at a time. The number is the number of the contest.
CREATE TABLE cbc.contests (
    id            serial PRIMARY KEY,
    state         text NOT NULL CHECK (state IN ('open', 'closed')),
    source_chat   bigint NOT NULL,
    start_msg     bigint NOT NULL,
    start_at      timestamptz NOT NULL,
    start_link    text,
    emoji         text NOT NULL,                  -- the first emoji of the start
    emoji_entity  jsonb,                          -- its custom emoji entity, NULL for a plain one
    final_msg     bigint,
    final_at      timestamptz,
    final_link    text,
    winners_total int,                            -- how many in the list of the final post
    winners_count int,                            -- how many published (at most max_winners)
    winners       text[],                         -- published, in the order of the list
    winners_all   text[],                         -- the whole list of the final post
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX cbc_contests_one_open ON cbc.contests ((1)) WHERE state = 'open';

-- A post of a contest on its way: to the target channel, then to the bot.
CREATE TABLE cbc.contest_posts (
    id           bigserial PRIMARY KEY,
    contest_id   int NOT NULL REFERENCES cbc.contests (id),
    phase        text NOT NULL CHECK (phase IN ('start', 'final')),
    source_msg   bigint NOT NULL,
    plain        text NOT NULL,
    entities     jsonb NOT NULL DEFAULT '[]',
    media_chat   bigint,                          -- the picture: the post of the source channel
    media_msg    bigint,
    target_chat  bigint NOT NULL,
    account_id   bigint NOT NULL,
    publish_at   timestamptz NOT NULL,
    state        text NOT NULL CHECK (state IN ('queued', 'published', 'done', 'failed')),
    target_msg   bigint,
    target_link  text,
    error        text,
    report_chat  bigint,                          -- the work group the report goes to
    shown        text,
    edits        int NOT NULL DEFAULT 0,
    closed       boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (contest_id, phase)
);

-- Posts of the source channel that are not taken, and why: told in the work group once.
CREATE TABLE cbc.contest_skips (
    source_chat bigint NOT NULL,
    source_msg  bigint NOT NULL,
    reason      text NOT NULL,
    at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_chat, source_msg)
);
