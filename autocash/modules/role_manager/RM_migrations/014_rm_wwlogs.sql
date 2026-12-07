-- RM: the group role `wwlogs` (customer, 2026-12-02, D-ORDERS-17): the log of the closed withdrawals - orders writes
-- there «Заявка … на кассе … была закрыта» with the deposits that paid it. Never read: only written to.
INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('wwlogs', 'group', 'WWlogs', 'presence', 14)
ON CONFLICT (code) DO NOTHING;
