-- RM (customer, 2026-12-08, D-RM-28): the group role `kpi` is removed. The KPI line of Autosup 1.0 goes to the
-- group focus (AS kpi_roles). No group had the role; any that has it now falls back to `other`.

UPDATE rm_groups SET role = 'other' WHERE role = 'kpi';
DELETE FROM rm_permissions WHERE role = 'kpi';
DELETE FROM rm_roles WHERE code = 'kpi' AND scope = 'group';
