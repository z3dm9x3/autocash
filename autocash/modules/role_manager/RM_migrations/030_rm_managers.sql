-- The managers (D-RM-32): code (latin, /grole … manager danil, /urole … manager danil) -> the name in the sheet of
-- the kassas (Данил) and other spellings. Written by Role Manager from `managers` of its config at every start.
CREATE TABLE IF NOT EXISTS rm_managers (
    code text PRIMARY KEY,
    name text NOT NULL,
    aliases text[] NOT NULL DEFAULT '{}'
);
-- A user with the role manager is a named manager: the code of rm_managers (the signature «В работе — Данил»).
ALTER TABLE rm_users ADD COLUMN IF NOT EXISTS manager_code text;
CREATE OR REPLACE VIEW rm_v_users AS SELECT * FROM rm_users;
CREATE OR REPLACE VIEW rm_v_managers AS SELECT * FROM rm_managers;
