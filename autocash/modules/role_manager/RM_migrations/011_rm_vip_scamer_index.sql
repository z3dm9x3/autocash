-- RM (customer, 2026-12-01, D-RM-20, D-RM-21, D-IX-1):
--   user_vip - a user role, for now exactly the same as `user` everywhere (not personnel, answered by Autosup,
--              his pairs are active links of players);
--   scamer   - a mark of a user (not a role): /urole <TGID> scamer | -scamer. A player is a scamer when one of his
--              TGIDs is; taking the mark off one user takes it off every user of his player;
--   index    - the group of the cards of the module index (IX): u / p / g. Not read by the core (presence).

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('user_vip', 'user', 'User VIP', NULL, 2),
    ('index', 'group', 'Index', 'presence', 10)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE rm_users ADD COLUMN IF NOT EXISTS scamer boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS rm_users_scamer ON rm_users (tg_id) WHERE scamer;
