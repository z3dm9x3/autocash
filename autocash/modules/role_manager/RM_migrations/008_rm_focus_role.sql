-- RM: the group role `focus` (D-FC-1): the group of the module Focus - notices "Нужна помощь…" and the board.
-- Not read by the core (policy presence): /fc comes as a command of any chat, the rest FC writes itself.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('focus', 'group', 'Focus', 'presence', 7)
ON CONFLICT (code) DO NOTHING;
