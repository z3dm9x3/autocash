-- RM: the group role `cbc` (D-CBC-1): the work group of the submodule CB Content (combinator/CBC).
-- Not read by the core (policy presence): /cbc and the messages it waits for are taken by CBC itself.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('cbc', 'group', 'CBC', 'presence', 5)
ON CONFLICT (code) DO NOTHING;
