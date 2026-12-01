-- FC (D-FC-7): the watch list of /fc add, /fc del. What focus reacts to = the usernames of the pool accounts
-- + the rows with active, - the rows without it. A row for a pool username is only «taken off» (active = false).
CREATE TABLE fc_watch (
    username text        PRIMARY KEY,                -- lower case, no @
    active   boolean     NOT NULL,                   -- true: added by /fc add; false: a pool username taken off
    by_user  bigint,
    at       timestamptz NOT NULL DEFAULT now()
);

-- Usernames tagged that are not accounts of the pool (the accounts are in "tagged").
ALTER TABLE fc_requests ADD COLUMN tagged_names text[] NOT NULL DEFAULT '{}';
