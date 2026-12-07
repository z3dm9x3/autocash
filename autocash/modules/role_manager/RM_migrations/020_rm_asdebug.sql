-- RM (customer, 2026-12-07, D-AS-30): the group role `asdebug` - the cards of deposits posted (or forwarded) there are
-- the deposits of every tester of Autosup 1.0 in the debug mode (/asd), whoever's TGID or MelID they name. Read
-- (policy full): the messages are stored; no template sorts them, so orders never takes them as real cards.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('asdebug', 'group', 'AS debug', 'full', 16)
ON CONFLICT (code) DO NOTHING;
