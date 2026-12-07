-- RM (customer, 2026-12-02, D-RM-24): the group role `command` - every command of every module works there,
-- whatever the group role the command asks for (/obx, /as, /qk, /fc, /cbc, u|p|g ...), and from the account of the pool
-- itself. The rights of the user stay as they are. Not read: policy presence.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('command', 'group', 'Command', 'presence', 15)
ON CONFLICT (code) DO NOTHING;
