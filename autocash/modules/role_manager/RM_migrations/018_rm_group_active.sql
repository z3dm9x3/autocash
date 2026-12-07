-- RM (customer, 2026-12-03, D-RM-25): the status `active` of the groups dop and ww - cards (requests) came into the
-- group in the last 14 days. A status, not a role. Checked every day at 01:00 MSK (RM_active.py); Polygon (role
-- polygon) is not checked. `/rm list [dop|ww] active` shows them; the changes go to `logs`.

ALTER TABLE rm_groups ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT false;
ALTER TABLE rm_groups ADD COLUMN IF NOT EXISTS active_since timestamptz;
CREATE INDEX IF NOT EXISTS rm_groups_active ON rm_groups (role) WHERE active;

-- The checks done: one row per check day (MSK), so a restart does not repeat the check of the day.
CREATE TABLE IF NOT EXISTS rm_active_runs (
    day     date        PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    changed int         NOT NULL DEFAULT 0
);
