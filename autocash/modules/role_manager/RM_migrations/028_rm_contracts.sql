-- The data contract of Role Manager for other modules (TZ-14, D-ARCH-1): read only these views.
CREATE OR REPLACE VIEW rm_v_users AS SELECT * FROM rm_users;
CREATE OR REPLACE VIEW rm_v_groups AS SELECT * FROM rm_groups;
CREATE OR REPLACE VIEW rm_v_roles AS SELECT * FROM rm_roles;
