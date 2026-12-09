-- RM (customer, 2026-12-08, D-RM-29): a group `sup` of one kassa - `/grole <ID> sup <КАССА>`. Not a role of its own
-- (the list of roles stays short): the role is `sup`, the kassa is a mark of the group. One group per kassa.

ALTER TABLE rm_groups ADD COLUMN sup_kassa text;
CREATE UNIQUE INDEX rm_groups_sup_kassa ON rm_groups (lower(sup_kassa)) WHERE sup_kassa IS NOT NULL;
