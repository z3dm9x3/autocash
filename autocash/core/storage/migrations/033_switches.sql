-- The switch registry (customer 2026-12-21, D-CORE-1): every global `/<name> on|off` of Autocash is a row here.
-- Autocash keeps it in memory and reads it again every few seconds, so a change made outside (the kassa site) applies
-- without a restart. A module registers its switch at start: a new row gets the module's current state (migrated),
-- else its default. `is_on`: the word `on` is reserved in SQL.
CREATE TABLE switches (
    name       text        PRIMARY KEY,              -- the command without the slash: rq, qk, qk2, web
    is_on      boolean     NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now(),   -- when it took its current state
    changed_by text,                                 -- TGID of the person, `site:<login>`, or NULL (registered)
    title      text        NOT NULL,                 -- what the site shows
    command    text        NOT NULL,                 -- `/rq`
    site       boolean     NOT NULL DEFAULT true     -- false: the site shows it but may not change it (/web)
);
