-- RM (customer, 2026-12-02, D-RM-23): the group role `failchek` (013) is renamed `failcheck` - a typo in the name.
-- The groups keep their role under the new name; rm_history keeps the old records as they were.

INSERT INTO rm_roles (code, scope, title, policy, sort)
SELECT 'failcheck', scope, 'Failcheck', policy, sort FROM rm_roles WHERE code = 'failchek'
ON CONFLICT (code) DO NOTHING;
INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('failcheck', 'group', 'Failcheck', 'full', 13)
ON CONFLICT (code) DO NOTHING;

UPDATE rm_groups SET role = 'failcheck' WHERE role = 'failchek';
DELETE FROM rm_roles WHERE code = 'failchek';
