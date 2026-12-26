-- CK: a failcheck with an outcome (customer 2026-12-25, D-CK-24): the reward chosen (a freebet or freespins), credited or
-- refused - by the buttons of the card or on the site.
ALTER TABLE ck_cards
    ADD COLUMN fc_state   text NOT NULL DEFAULT 'new' CHECK (fc_state IN ('new', 'chosen', 'done', 'refused')),
    ADD COLUMN fc_kind    text CHECK (fc_kind IN ('freebet', 'freespin')),
    ADD COLUMN fc_prev    text CHECK (fc_prev IN ('new', 'chosen', 'done')),  -- the state before the refusal
    ADD COLUMN chosen_at  timestamptz,
    ADD COLUMN chosen_by  bigint,
    ADD COLUMN final_at   timestamptz,                       -- credited
    ADD COLUMN final_by   bigint,
    ADD COLUMN buttons    boolean NOT NULL DEFAULT false,    -- the card is of the bot and has buttons
    ADD COLUMN test       boolean NOT NULL DEFAULT false,    -- made by CK_cli: no link to YouTrack, not in the numbers
    ADD CONSTRAINT ck_cards_fc_chosen CHECK (fc_state <> 'chosen' OR fc_kind IS NOT NULL);

-- The cards of before: 🕊 or «+» - credited (customer: the old 🕊 move as ✅).
UPDATE ck_cards SET fc_state = 'done', fc_prev = 'new', final_at = coalesce(dove_at, closed_at), final_by = closed_by
 WHERE role = 'failcheck' AND removed_at IS NULL AND closed_at IS NOT NULL;

CREATE INDEX ck_cards_fail_i ON ck_cards (created_at) WHERE role = 'failcheck' AND removed_at IS NULL;

-- Who did what with a failcheck. `via`: bot - a button, site - the tab Failcheck.
CREATE TABLE ck_fail_log (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    card_id    bigint NOT NULL REFERENCES ck_cards (id) ON DELETE CASCADE,
    at         timestamptz NOT NULL DEFAULT now(),
    actor      bigint,
    via        text NOT NULL CHECK (via IN ('bot', 'site')),
    state_from text NOT NULL,
    state_to   text NOT NULL,
    kind_from  text,
    kind_to    text
);
CREATE INDEX ck_fail_log_card_i ON ck_fail_log (card_id, id);

-- The test card of CK_cli (D-CK-24): the running module makes it, presses its buttons from an account of the pool and
-- takes it away. Only cards with `test`.
CREATE TABLE ck_drive (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    action     text NOT NULL CHECK (action IN ('create', 'press', 'remove')),
    card_id    bigint,
    data       text,
    account_id bigint,
    done_at    timestamptz,
    task_id    bigint,
    error      text
);
