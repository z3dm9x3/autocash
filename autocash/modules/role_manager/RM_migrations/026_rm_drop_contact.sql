-- RM: the contact protocols contact.first / contact.second are abolished (D-RM-30, TZ-04 part B): RM registers a new
-- person of a private dialog as `user` only. The columns kept which protocol was run; nobody reads them.
-- The rows of protocol_runs with contact.* stay (history).
ALTER TABLE rm_users DROP COLUMN IF EXISTS contact_protocol;
ALTER TABLE rm_users DROP COLUMN IF EXISTS contact_at;
