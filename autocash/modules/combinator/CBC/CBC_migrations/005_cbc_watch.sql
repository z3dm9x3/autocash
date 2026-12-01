-- CBC watcher (D-CBC-14): /cbc w <channel> <text> [pic] [day] <time> trg="word" - a new post of the channel with
-- the word becomes a send of a ready text with a link to that post. The watcher is a run of the kind `watch`
-- (state queued while it watches, /cbc del ends it); each post it takes is a run of a post (how 'watch', parent).

ALTER TABLE cbc.runs DROP CONSTRAINT IF EXISTS runs_kind_check;
ALTER TABLE cbc.runs ADD CONSTRAINT runs_kind_check CHECK (kind IN ('addtext', 'addpic', 'post', 'watch'));
ALTER TABLE cbc.runs
    ADD COLUMN watch_ref  text,                   -- watch: the channel as written in the command
    ADD COLUMN watch_chat bigint,                 -- watch: its marked id, once resolved
    ADD COLUMN watch_user text,                   -- watch: its public name, for links everyone opens
    ADD COLUMN trg        text,                   -- watch: the word looked for in a new post
    ADD COLUMN delay_s    double precision,       -- watch: the send this long after the post (NULL: day + time)
    ADD COLUMN parent     bigint,                 -- a post taken by a watcher: the watcher
    ADD COLUMN post_chat  bigint;                 -- a post taken by a watcher: its channel
CREATE UNIQUE INDEX cbc_runs_hit ON cbc.runs (parent, src_msg) WHERE parent IS NOT NULL;
