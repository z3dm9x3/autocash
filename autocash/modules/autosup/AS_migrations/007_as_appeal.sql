-- AS: the openings belong to appeals (TS terms, D-TS-10): cleared with the appeals, ticket_id -> appeal_id.

TRUNCATE as_openings;
ALTER TABLE as_openings RENAME COLUMN ticket_id TO appeal_id;
