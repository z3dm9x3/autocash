-- RM (customer, 2026-12-08, D-RM-27): the group roles of the support bot. Labels only: no module reads them yet.
--   botincome - the store of requests, the incoming line of the support bot (read: full)
--   bothold   - the store of the appeals in work (read: full)
--   botsup    - the work chat of the operator (read: full)
--   botlog    - the logs of the bot (written only: presence, like wwlogs / kpi)

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('botincome', 'group', 'Bot Income', 'full', 18),
    ('bothold', 'group', 'Bot Hold', 'full', 19),
    ('botsup', 'group', 'Bot Sup', 'full', 20),
    ('botlog', 'group', 'Bot Log', 'presence', 21)
ON CONFLICT (code) DO NOTHING;
