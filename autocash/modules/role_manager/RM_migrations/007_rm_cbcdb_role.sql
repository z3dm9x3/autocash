-- RM: the group role `cbcdb` (D-CBC-12): the base group of CB Content - a card for every text and picture.
-- Not read by the core (policy presence): CBC takes its messages itself.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('cbcdb', 'group', 'CBC DB', 'presence', 6)
ON CONFLICT (code) DO NOTHING;
