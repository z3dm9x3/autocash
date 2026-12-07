-- AS: the answers wait for 15 s of silence of the player (customer 2026-12-02, D-AS-16): his messages wait here and
-- are handled together once he is silent; the moment the operator first wrote in an appeal (Autosup then does not
-- start a flow by itself any more).
CREATE TABLE as_pending (
    tg_id      bigint      NOT NULL,
    account_id bigint      NOT NULL,
    msg_id     bigint      NOT NULL,
    msg_date   timestamptz NOT NULL,
    text       text,
    taken      boolean     NOT NULL DEFAULT true,  -- handed to TS (a player's message of an appeal)
    added_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tg_id, account_id, msg_id)
);
ALTER TABLE as_openings ADD COLUMN operator_at timestamptz;
