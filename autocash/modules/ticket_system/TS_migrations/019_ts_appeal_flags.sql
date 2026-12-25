-- The flags of an appeal (D-TS-19): an abstract mark that stands or not. One row per setting: who set it, why, when it
-- was set and cleared; the same flag may be set again later - a new row. Not the flag of an order (D-TS-16).
CREATE TABLE ts_appeal_flags (
    id           bigserial   PRIMARY KEY,
    appeal_id    bigint      NOT NULL REFERENCES ts_appeals (id) ON DELETE CASCADE,
    flag         text        NOT NULL,             -- the code: duplicate, ...
    source       text        NOT NULL,             -- who sets it: chat, ...
    reason       text,
    set_at       timestamptz NOT NULL DEFAULT now(),
    cleared_at   timestamptz,                      -- NULL: the flag stands
    clear_reason text
);
-- One standing flag of a source at a time.
CREATE UNIQUE INDEX ts_appeal_flags_standing ON ts_appeal_flags (appeal_id, flag, source) WHERE cleared_at IS NULL;
CREATE INDEX ts_appeal_flags_appeal ON ts_appeal_flags (appeal_id, id);

-- true: set now; false: it stands already (the first reason and time stay) or there is no such appeal.
CREATE FUNCTION ts_set_flag(p_appeal bigint, p_flag text, p_source text, p_reason text DEFAULT NULL)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE n int;
BEGIN
    INSERT INTO ts_appeal_flags (appeal_id, flag, source, reason)
    SELECT id, p_flag, p_source, p_reason FROM ts_appeals WHERE id = p_appeal
    ON CONFLICT (appeal_id, flag, source) WHERE cleared_at IS NULL DO NOTHING;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n > 0;
END $$;

-- true: cleared now; false: it does not stand.
CREATE FUNCTION ts_clear_flag(p_appeal bigint, p_flag text, p_source text, p_reason text DEFAULT NULL)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE n int;
BEGIN
    UPDATE ts_appeal_flags SET cleared_at = now(), clear_reason = p_reason
    WHERE appeal_id = p_appeal AND flag = p_flag AND source = p_source AND cleared_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n > 0;
END $$;

CREATE VIEW ts_v_appeal_flags AS
SELECT id, appeal_id, flag, source, reason, set_at, cleared_at, clear_reason FROM ts_appeal_flags;

-- The sheet of the appeals shows the standing flags.
CREATE OR REPLACE VIEW ts_v_appeals AS
SELECT id, player_id, category, class, case_type, status, step, stage, subject_kind, subject_id, fields, origin, debug,
       opened_at, last_msg_at, closed_at, close_reason, merged_into, updated_at,
       ARRAY(SELECT DISTINCT f.flag FROM ts_appeal_flags f WHERE f.appeal_id = a.id AND f.cleared_at IS NULL
             ORDER BY f.flag) AS flags
FROM ts_appeals a;
