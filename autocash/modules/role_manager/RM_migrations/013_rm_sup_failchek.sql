-- RM: the group roles `sup` and `failchek` (customer, 2026-12-02, D-RM-23): the groups of the future module
-- Cashcard (CK) - an operator forwards a deposit request there, CK turns it into a card for the kassa.
-- Step 1: both are read (policy full), so their messages are kept in `messages` and the history can be read by
-- /backfill; the format of the cards is taken from that history before CK is written.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('sup', 'group', 'Sup', 'full', 12),
    ('failchek', 'group', 'Failchek', 'full', 13)
ON CONFLICT (code) DO NOTHING;
