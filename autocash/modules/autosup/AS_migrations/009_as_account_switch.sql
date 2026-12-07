-- AS: the switch /as on|off of every account of the pool (customer 2026-12-03, D-AS-18): a new account is off, an
-- admin or dev writes /as on on it. The accounts that exist keep the state of the old common switch.
CREATE TABLE as_account_settings (
    account_id bigint      PRIMARY KEY,
    enabled    boolean     NOT NULL,
    updated_by bigint,
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO as_account_settings (account_id, enabled)
    SELECT a.account_id, s.enabled FROM accounts a, as_settings s WHERE s.id = 1;
