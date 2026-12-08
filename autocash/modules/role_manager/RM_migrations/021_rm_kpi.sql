-- RM (customer, 2026-12-08, D-AS-33): the group role `kpi` - Autosup 1.0 writes there «игроку … нужна помощь в
-- обращении … с кейсом …» when an appeal goes to the operator. Written only (policy presence): not read.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('kpi', 'group', 'KPI', 'presence', 17)
ON CONFLICT (code) DO NOTHING;
