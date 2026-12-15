-- RM (customer, 2026-12-11, D-RM-31 / D-BOT-8): the task group of a manager, like the sup of a kassa (D-RM-29).
-- `/grole manager <Имя>` - the group gets the group role `mgr` (shown as «manager»: the code `manager` is the role of
-- users, one code is one role in any scope) and the mark of its manager `rm_groups.manager_name`; without a name - the
-- common task group. The bot posts the tasks of the cashiers there (cards with buttons, the board); its messages are
-- not read: presence.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('mgr', 'group', 'Manager', 'presence', 22)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE rm_groups ADD COLUMN manager_name text;
CREATE UNIQUE INDEX rm_groups_manager_name ON rm_groups (lower(manager_name)) WHERE manager_name IS NOT NULL;
