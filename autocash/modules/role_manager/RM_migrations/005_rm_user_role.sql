-- RM: the default role of a person is `user` (was `guest`); `player` is no role (D-RM-18, customer 2026-11-25).
-- A player is the PlayerID of the module players: links TGID - MelID, not a role of rm_users.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('user', 'user', 'User', NULL, 1)
ON CONFLICT (code) DO NOTHING;

UPDATE rm_users SET role = 'user', updated_at = now() WHERE role IN ('guest', 'player');
INSERT INTO rm_permissions (role, command)
SELECT 'user', command FROM rm_permissions WHERE role IN ('guest', 'player')
ON CONFLICT DO NOTHING;
DELETE FROM rm_permissions WHERE role IN ('guest', 'player');
ALTER TABLE rm_users ALTER COLUMN role SET DEFAULT 'user';
DELETE FROM rm_roles WHERE code IN ('guest', 'player');
