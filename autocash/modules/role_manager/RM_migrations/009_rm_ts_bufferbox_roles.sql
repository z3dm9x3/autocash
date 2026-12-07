-- RM: the group roles `ts` and `bufferbox` (customer, 2026-12-01).
--   ts        - the group of the tickets of withdrawals (TS, D-TS-8): Autosup publishes every ticket there; it is
--               read (policy full): a reply with a TicketID to a message is a proof of that ticket;
--   bufferbox - the buffer of the Outbox (D-OBX-10): a forward of a message of a group the account of the task is
--               not in goes through it. Never read: the Outbox only writes there.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES
    ('ts', 'group', 'TS', 'full', 8),
    ('bufferbox', 'group', 'Bufferbox', 'presence', 9)
ON CONFLICT (code) DO NOTHING;
